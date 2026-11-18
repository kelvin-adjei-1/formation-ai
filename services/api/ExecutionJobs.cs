using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.Extensions.Hosting;
using Npgsql;

sealed record CreateExecutionJobRequest(
    int PlanVersion, string? PlanHash, string? ArtifactHash, string? BaseCommit, string? Operation);

sealed record CompleteExecutionJobRequest(
    string? Status, int? ExitCode, string? StdoutSummary, string? StderrSummary);

static class ExecutionJobs
{
    private const string Operation = "apply_approved_patch_and_run_fixture_tests";
    private const int PolicyVersion = 1;
    private const int MaxOutputBytes = 12 * 1024;
    private const int LeaseSeconds = 30;
    private const int JobDeadlineMinutes = 2;
    private static readonly Regex IdempotencyKeyPattern = new(
        @"\A[A-Za-z0-9._:-]{1,128}\z", RegexOptions.CultureInvariant);
    private static readonly Regex WorkerIdPattern = new(
        @"\A[A-Za-z0-9._-]{1,64}\z", RegexOptions.CultureInvariant);

    public static void MapExecutionJobs(this WebApplication app)
    {
        app.MapPost("/api/runs/{id:guid}/jobs", CreateJobAsync).RequireAuthorization();
        app.MapGet("/api/jobs/{id:guid}", GetJobAsync).RequireAuthorization();
        app.MapPost("/api/jobs/{id:guid}/cancel", CancelJobAsync).RequireAuthorization();
        app.MapPost("/internal/jobs/claim", ClaimJobAsync);
        app.MapPost("/internal/jobs/{id:guid}/heartbeat", HeartbeatAsync);
        app.MapPost("/internal/jobs/{id:guid}/complete", CompleteJobAsync);
    }

    private static async Task<IResult> CreateJobAsync(
        Guid id, CreateExecutionJobRequest input, HttpContext context,
        NpgsqlDataSource db, CancellationToken ct)
    {
        var idempotencyKey = context.Request.Headers["Idempotency-Key"].ToString();
        if (!IdempotencyKeyPattern.IsMatch(idempotencyKey) ||
            input.PlanVersion < 1 ||
            !IsLowerHex(input.PlanHash, 64) ||
            !IsLowerHex(input.ArtifactHash, 64) ||
            !IsLowerHex(input.BaseCommit, 40) ||
            input.Operation != Operation)
        {
            return Results.ValidationProblem(new Dictionary<string, string[]>
            {
                ["job"] = ["Provide a valid idempotency key and the exact approved artifact identity and operation."]
            });
        }

        var requestHash = HashText(string.Join('\n',
            id.ToString("D"), input.PlanVersion, input.PlanHash, input.ArtifactHash,
            input.BaseCommit, input.Operation));

        await using var connection = await db.OpenConnectionAsync(ct);
        await using var transaction = await connection.BeginTransactionAsync(ct);

        var existing = await FindIdempotentJobAsync(
            connection, transaction, LocalAuthentication.OwnerId, idempotencyKey, ct);
        if (existing is not null)
        {
            await transaction.CommitAsync(ct);
            return existing.RequestHash == requestHash
                ? Results.Ok(new { jobId = existing.JobId, status = existing.Status, replayed = true })
                : Results.Conflict(new { message = "The idempotency key was already used for a different request." });
        }

        await using var verify = new NpgsqlCommand(
            """
            SELECT r.status,r.base_commit,t.project_id,project.base_commit,
                   c.plan_version,c.plan_hash,c.base_commit,c.diff_hash,
                   p.version,p.artifact_hash,p.base_commit,
                   a.id,a.approved,a.actor_id,a.project_id,a.plan_version,a.base_commit,
                   CASE WHEN octet_length(c.diff) <= $3 THEN c.diff END
            FROM runs r
            JOIN tasks t ON t.id=r.task_id
            JOIN projects project ON project.id=t.project_id
            JOIN change_previews c ON c.run_id=r.id
            JOIN LATERAL (
              SELECT version,artifact_hash,base_commit FROM plan_versions
              WHERE run_id=r.id ORDER BY version DESC LIMIT 1
            ) p ON true
            LEFT JOIN approvals a ON a.run_id=r.id AND a.gate='Execution'
              AND a.artifact_hash=c.diff_hash AND a.project_id=t.project_id
              AND a.plan_version=c.plan_version AND a.base_commit=c.base_commit
            WHERE r.id=$1 AND t.owner_id=$2
            FOR UPDATE OF r FOR SHARE OF project,c,t
            """, connection, transaction);
        verify.Parameters.AddWithValue(id);
        verify.Parameters.AddWithValue(LocalAuthentication.OwnerId);
        verify.Parameters.AddWithValue(ChangePreview.MaxPatchBytes);
        await using var reader = await verify.ExecuteReaderAsync(ct);
        if (!await reader.ReadAsync(ct))
            return Results.NotFound(new { message = "Run or preview not found." });

        var runStatus = reader.GetString(0);
        var runCommit = reader.GetString(1);
        var projectId = reader.GetGuid(2);
        var projectCommit = reader.GetString(3);
        var previewPlanVersion = reader.GetInt32(4);
        var previewPlanHash = reader.GetString(5);
        var previewCommit = reader.GetString(6);
        var previewHash = reader.GetString(7);
        var currentPlanVersion = reader.GetInt32(8);
        var currentPlanHash = reader.GetString(9);
        var currentPlanCommit = reader.GetString(10);
        var approvalExists = !reader.IsDBNull(11);
        var approvalId = approvalExists ? reader.GetGuid(11) : Guid.Empty;
        var approvalMatches = approvalExists && reader.GetBoolean(12) &&
            reader.GetString(13) == LocalAuthentication.OwnerId &&
            !reader.IsDBNull(14) && reader.GetGuid(14) == projectId &&
            !reader.IsDBNull(15) && reader.GetInt32(15) == previewPlanVersion &&
            !reader.IsDBNull(16) && reader.GetString(16) == previewCommit;
        var previewDiff = reader.IsDBNull(17) ? null : reader.GetString(17);
        await reader.DisposeAsync();

        if (approvalMatches)
        {
            await using var approval = new NpgsqlCommand(
                """
                SELECT 1 FROM approvals WHERE id=$1 AND run_id=$2 AND gate='Execution'
                  AND approved AND actor_id=$3 AND project_id=$4 AND plan_version=$5
                  AND artifact_hash=$6 AND base_commit=$7 FOR SHARE
                """, connection, transaction);
            approval.Parameters.AddWithValue(approvalId);
            approval.Parameters.AddWithValue(id);
            approval.Parameters.AddWithValue(LocalAuthentication.OwnerId);
            approval.Parameters.AddWithValue(projectId);
            approval.Parameters.AddWithValue(previewPlanVersion);
            approval.Parameters.AddWithValue(previewHash);
            approval.Parameters.AddWithValue(previewCommit);
            approvalMatches = await approval.ExecuteScalarAsync(ct) is not null;
        }

        var current = runStatus == "PlanApproved" &&
            runCommit == projectCommit && previewCommit == runCommit &&
            currentPlanVersion == previewPlanVersion &&
            currentPlanHash == previewPlanHash && currentPlanCommit == previewCommit &&
            input.PlanVersion == previewPlanVersion &&
            input.PlanHash == previewPlanHash &&
            input.ArtifactHash == previewHash &&
            input.BaseCommit == previewCommit && approvalMatches &&
            ChangePreview.IsValidArtifact(previewDiff, previewHash);
        if (!current)
            return Results.Conflict(new { message = "A current, explicitly approved preview is required to create a job." });

        var jobId = Guid.NewGuid();
        await using var insert = new NpgsqlCommand(
            """
            INSERT INTO execution_jobs(
              id,run_id,project_id,owner_id,execution_approval_id,plan_version,
              plan_hash,artifact_hash,base_commit,operation,policy_version,
              idempotency_key,request_hash,deadline_at)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,now()+make_interval(mins => $14))
            ON CONFLICT (owner_id,idempotency_key) DO NOTHING
            """, connection, transaction);
        insert.Parameters.AddWithValue(jobId);
        insert.Parameters.AddWithValue(id);
        insert.Parameters.AddWithValue(projectId);
        insert.Parameters.AddWithValue(LocalAuthentication.OwnerId);
        insert.Parameters.AddWithValue(approvalId);
        insert.Parameters.AddWithValue(previewPlanVersion);
        insert.Parameters.AddWithValue(previewPlanHash);
        insert.Parameters.AddWithValue(previewHash);
        insert.Parameters.AddWithValue(previewCommit);
        insert.Parameters.AddWithValue(Operation);
        insert.Parameters.AddWithValue(PolicyVersion);
        insert.Parameters.AddWithValue(idempotencyKey);
        insert.Parameters.AddWithValue(requestHash);
        insert.Parameters.AddWithValue(JobDeadlineMinutes);
        var inserted = await insert.ExecuteNonQueryAsync(ct);

        var resolved = await FindIdempotentJobAsync(
            connection, transaction, LocalAuthentication.OwnerId, idempotencyKey, ct);
        if (resolved is null)
            return Results.Problem(statusCode: 500, title: "The job request could not be recorded.");
        if (resolved.RequestHash != requestHash)
            return Results.Conflict(new { message = "The idempotency key was already used for a different request." });

        if (inserted == 1)
        {
            await AddEventAsync(connection, transaction, jobId, "requested", "user",
                LocalAuthentication.OwnerId, null, "queued",
                JsonSerializer.Serialize(new { operation = Operation, policyVersion = PolicyVersion }), ct);
        }

        await transaction.CommitAsync(ct);
        return inserted == 1
            ? Results.Accepted($"/api/jobs/{resolved.JobId}", new { jobId = resolved.JobId, status = resolved.Status })
            : Results.Ok(new { jobId = resolved.JobId, status = resolved.Status, replayed = true });
    }

    private static async Task<IResult> GetJobAsync(
        Guid id, NpgsqlDataSource db, CancellationToken ct)
    {
        await using var connection = await db.OpenConnectionAsync(ct);
        await using var transaction = await connection.BeginTransactionAsync(ct);
        if (!await IsOwnedJobAsync(connection, transaction, id, LocalAuthentication.OwnerId, ct))
            return Results.NotFound(new { message = "Job not found." });

        await using var command = new NpgsqlCommand(
            """
            SELECT id,run_id,project_id,status,operation,policy_version,plan_version,
                   plan_hash,artifact_hash,base_commit,created_at,started_at,completed_at,
                   deadline_at,cancel_requested_at,exit_code,stdout_summary,stderr_summary,
                   failure_code
            FROM execution_jobs WHERE id=$1 AND owner_id=$2
            """, connection, transaction);
        command.Parameters.AddWithValue(id);
        command.Parameters.AddWithValue(LocalAuthentication.OwnerId);
        await using var reader = await command.ExecuteReaderAsync(ct);
        if (!await reader.ReadAsync(ct))
            return Results.NotFound(new { message = "Job not found." });
        var job = new
        {
            jobId = reader.GetGuid(0),
            runId = reader.GetGuid(1),
            projectId = reader.GetGuid(2),
            status = reader.GetString(3),
            operation = reader.GetString(4),
            policyVersion = reader.GetInt32(5),
            planVersion = reader.GetInt32(6),
            planHash = reader.GetString(7),
            artifactHash = reader.GetString(8),
            baseCommit = reader.GetString(9),
            createdAt = reader.GetDateTime(10),
            startedAt = reader.IsDBNull(11) ? (DateTime?)null : reader.GetDateTime(11),
            completedAt = reader.IsDBNull(12) ? (DateTime?)null : reader.GetDateTime(12),
            deadlineAt = reader.GetDateTime(13),
            cancellationRequested = !reader.IsDBNull(14),
            exitCode = reader.IsDBNull(15) ? (int?)null : reader.GetInt32(15),
            stdoutSummary = reader.GetString(16),
            stderrSummary = reader.GetString(17),
            failureCode = reader.IsDBNull(18) ? null : reader.GetString(18)
        };
        await reader.DisposeAsync();
        await transaction.CommitAsync(ct);
        return Results.Ok(job);
    }

    private static async Task<IResult> CancelJobAsync(
        Guid id, NpgsqlDataSource db, CancellationToken ct)
    {
        await using var connection = await db.OpenConnectionAsync(ct);
        await using var transaction = await connection.BeginTransactionAsync(ct);
        if (!await IsOwnedJobAsync(connection, transaction, id, LocalAuthentication.OwnerId, ct))
            return Results.NotFound(new { message = "Job not found." });

        await ExpireLeasesAsync(connection, transaction, id, ct);
        await using var select = new NpgsqlCommand(
            "SELECT status,cancel_requested_at FROM execution_jobs WHERE id=$1 AND owner_id=$2 FOR UPDATE",
            connection, transaction);
        select.Parameters.AddWithValue(id);
        select.Parameters.AddWithValue(LocalAuthentication.OwnerId);
        await using var reader = await select.ExecuteReaderAsync(ct);
        if (!await reader.ReadAsync(ct))
            return Results.NotFound(new { message = "Job not found." });
        var status = reader.GetString(0);
        var cancellationRequested = !reader.IsDBNull(1);
        await reader.DisposeAsync();

        if (status == "queued")
        {
            await using var update = new NpgsqlCommand(
                """
                UPDATE execution_jobs SET status='cancelled',cancel_requested_at=now(),
                  completed_at=now() WHERE id=$1
                """, connection, transaction);
            update.Parameters.AddWithValue(id);
            await update.ExecuteNonQueryAsync(ct);
            await AddEventAsync(connection, transaction, id, "cancelled", "user",
                LocalAuthentication.OwnerId, "queued", "cancelled",
                JsonSerializer.Serialize(new { outputHash = HashOutput("", "") }), ct);
            status = "cancelled";
            cancellationRequested = true;
        }
        else if (status == "running" && !cancellationRequested)
        {
            await using var update = new NpgsqlCommand(
                "UPDATE execution_jobs SET cancel_requested_at=now() WHERE id=$1",
                connection, transaction);
            update.Parameters.AddWithValue(id);
            await update.ExecuteNonQueryAsync(ct);
            await AddEventAsync(connection, transaction, id, "cancel_requested", "user",
                LocalAuthentication.OwnerId, "running", "running", "{}", ct);
            cancellationRequested = true;
        }

        await transaction.CommitAsync(ct);
        return Results.Ok(new { jobId = id, status, cancellationRequested });
    }

    private static async Task<IResult> ClaimJobAsync(
        HttpContext context, IConfiguration config, NpgsqlDataSource db, CancellationToken ct)
    {
        var auth = ValidateWorker(context, config, out var workerId);
        if (auth is not null) return auth;

        await using var connection = await db.OpenConnectionAsync(ct);
        await using var transaction = await connection.BeginTransactionAsync(ct);
        await ExpireLeasesAsync(connection, transaction, null, ct);

        await using var candidate = new NpgsqlCommand(
            """
            SELECT id FROM execution_jobs
            WHERE status='queued'
            ORDER BY created_at,id
            LIMIT 1
            FOR UPDATE SKIP LOCKED
            """, connection, transaction);
        var candidateValue = await candidate.ExecuteScalarAsync(ct);
        if (candidateValue is null)
        {
            await transaction.CommitAsync(ct);
            return Results.NoContent();
        }
        var jobId = (Guid)candidateValue;

        await using var details = new NpgsqlCommand(
            """
            SELECT j.run_id,j.project_id,j.owner_id,j.execution_approval_id,
                   j.plan_version,j.plan_hash,j.artifact_hash,j.base_commit,j.operation,
                   j.policy_version,j.deadline_at,j.deadline_at>now(),
                   CASE WHEN octet_length(c.diff) <= $2 THEN c.diff END,r.status,r.base_commit,
                   t.project_id,project.base_commit,p.version,p.artifact_hash,p.base_commit,
                   c.plan_version,c.plan_hash,c.base_commit,c.diff_hash,
                   a.run_id,a.gate,a.approved,a.actor_id,a.project_id,a.plan_version,
                   a.artifact_hash,a.base_commit,t.owner_id
            FROM execution_jobs j
            JOIN change_previews c ON c.run_id=j.run_id
            JOIN runs r ON r.id=j.run_id
            JOIN tasks t ON t.id=r.task_id
            JOIN projects project ON project.id=t.project_id
            JOIN LATERAL (
              SELECT version,artifact_hash,base_commit FROM plan_versions
              WHERE run_id=j.run_id ORDER BY version DESC LIMIT 1
            ) p ON true
            JOIN approvals a ON a.id=j.execution_approval_id
            WHERE j.id=$1
            FOR SHARE OF r,project,c,t,a
            """, connection, transaction);
        details.Parameters.AddWithValue(jobId);
        details.Parameters.AddWithValue(ChangePreview.MaxPatchBytes);
        await using var reader = await details.ExecuteReaderAsync(ct);
        if (!await reader.ReadAsync(ct))
            return Results.Problem(statusCode: 500, title: "The queued job has no immutable preview.");
        var runId = reader.GetGuid(0);
        var projectId = reader.GetGuid(1);
        var ownerId = reader.GetString(2);
        var approvalId = reader.GetGuid(3);
        var planVersion = reader.GetInt32(4);
        var planHash = reader.GetString(5);
        var artifactHash = reader.GetString(6);
        var baseCommit = reader.GetString(7);
        var operation = reader.GetString(8);
        var policyVersion = reader.GetInt32(9);
        var deadlineAt = reader.GetDateTime(10);
        var deadlineActive = reader.GetBoolean(11);
        var patch = reader.IsDBNull(12) ? null : reader.GetString(12);
        var runStatus = reader.GetString(13);
        var runCommit = reader.GetString(14);
        var taskProjectId = reader.GetGuid(15);
        var projectCommit = reader.GetString(16);
        var currentPlanVersion = reader.GetInt32(17);
        var currentPlanHash = reader.GetString(18);
        var currentPlanCommit = reader.GetString(19);
        var previewPlanVersion = reader.GetInt32(20);
        var previewPlanHash = reader.GetString(21);
        var previewCommit = reader.GetString(22);
        var previewHash = reader.GetString(23);
        var approvalRunId = reader.GetGuid(24);
        var approvalGate = reader.GetString(25);
        var approvalApproved = reader.GetBoolean(26);
        var approvalActorId = reader.GetString(27);
        var approvalProjectId = reader.IsDBNull(28) ? Guid.Empty : reader.GetGuid(28);
        var approvalPlanVersion = reader.IsDBNull(29) ? 0 : reader.GetInt32(29);
        var approvalArtifactHash = reader.GetString(30);
        var approvalBaseCommit = reader.IsDBNull(31) ? "" : reader.GetString(31);
        var taskOwner = reader.IsDBNull(32) ? null : reader.GetString(32);
        var authorized =
            ownerId == LocalAuthentication.OwnerId && taskOwner == ownerId &&
            operation == Operation && policyVersion == PolicyVersion &&
            approvalId != Guid.Empty &&
            runStatus == "PlanApproved" && runCommit == projectCommit &&
            taskProjectId == projectId && runCommit == baseCommit &&
            currentPlanVersion == planVersion && currentPlanHash == planHash &&
            currentPlanCommit == baseCommit && previewPlanVersion == planVersion &&
            previewPlanHash == planHash && previewCommit == baseCommit &&
            previewHash == artifactHash && approvalRunId == runId &&
            approvalGate == "Execution" && approvalApproved &&
            approvalActorId == ownerId && approvalProjectId == projectId &&
            approvalPlanVersion == planVersion && approvalArtifactHash == artifactHash &&
            approvalBaseCommit == baseCommit &&
            ChangePreview.IsValidArtifact(patch, artifactHash);
        await reader.DisposeAsync();

        if (!authorized || !deadlineActive)
        {
            await using var stale = new NpgsqlCommand(
                """
                UPDATE execution_jobs SET status='failed',completed_at=now(),
                  failure_code=$2 WHERE id=$1
                """, connection, transaction);
            stale.Parameters.AddWithValue(jobId);
            stale.Parameters.AddWithValue(authorized ? "job_deadline_expired" : "approval_or_artifact_stale");
            await stale.ExecuteNonQueryAsync(ct);
            await AddEventAsync(connection, transaction, jobId, "failed", "system",
                "job-control-plane", "queued", "failed",
                JsonSerializer.Serialize(new
                {
                    failureCode = authorized ? "job_deadline_expired" : "approval_or_artifact_stale",
                    outputHash = HashOutput("", "")
                }), ct);
            await transaction.CommitAsync(ct);
            return Results.NoContent();
        }

        var leaseToken = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32));
        var leaseHash = HashBytes(leaseToken);
        await using var claim = new NpgsqlCommand(
            """
            UPDATE execution_jobs SET status='running',started_at=now(),lease_owner=$2,
              lease_token_hash=$3,lease_expires_at=LEAST(deadline_at,now()+make_interval(secs => $4)),
              heartbeat_at=now()
            WHERE id=$1 AND status='queued'
            RETURNING lease_expires_at
            """, connection, transaction);
        claim.Parameters.AddWithValue(jobId);
        claim.Parameters.AddWithValue(workerId);
        claim.Parameters.AddWithValue(leaseHash);
        claim.Parameters.AddWithValue(LeaseSeconds);
        var leaseExpiresAtValue = await claim.ExecuteScalarAsync(ct);
        if (leaseExpiresAtValue is not DateTime leaseExpiresAt)
            return Results.Conflict(new { message = "The job is no longer available to claim." });
        await AddEventAsync(connection, transaction, jobId, "claimed", "worker",
            workerId, "queued", "running", "{}", ct);
        await transaction.CommitAsync(ct);

        return Results.Ok(new
        {
            jobId, runId, projectId, planVersion, planHash, artifactHash, baseCommit,
            operation, policyVersion, patch, leaseToken, leaseExpiresAt, deadlineAt
        });
    }

    private static async Task<IResult> HeartbeatAsync(
        Guid id, HttpContext context, IConfiguration config,
        NpgsqlDataSource db, CancellationToken ct)
    {
        var auth = ValidateWorker(context, config, out var workerId);
        if (auth is not null) return auth;
        var leaseToken = context.Request.Headers["X-FormationAI-Job-Lease"].ToString();
        if (!IsLowerHex(leaseToken, 64))
            return Results.Unauthorized();

        await using var connection = await db.OpenConnectionAsync(ct);
        await using var transaction = await connection.BeginTransactionAsync(ct);
        var lease = await GetLeaseAsync(connection, transaction, id, ct);
        if (lease is null)
            return Results.NotFound(new { message = "Job not found." });
        if (!LeaseMatches(lease, workerId, leaseToken))
            return Results.Conflict(new { message = "The job lease is invalid or no longer active." });
        if (!lease.Active)
        {
            await ExpireLeasesAsync(connection, transaction, id, ct);
            await transaction.CommitAsync(ct);
            return Results.Conflict(new { message = "The job lease expired." });
        }
        if (lease.CancellationRequested)
        {
            await transaction.CommitAsync(ct);
            return Results.Ok(new { jobId = id, status = "running", cancellationRequested = true });
        }

        await using var update = new NpgsqlCommand(
            """
            UPDATE execution_jobs SET heartbeat_at=now(),
              lease_expires_at=LEAST(deadline_at,now()+make_interval(secs => $2))
            WHERE id=$1 AND status='running'
            RETURNING lease_expires_at
            """, connection, transaction);
        update.Parameters.AddWithValue(id);
        update.Parameters.AddWithValue(LeaseSeconds);
        var leaseExpiresAtValue = await update.ExecuteScalarAsync(ct);
        if (leaseExpiresAtValue is not DateTime leaseExpiresAt)
            return Results.Conflict(new { message = "The job is no longer running." });
        await AddEventAsync(connection, transaction, id, "heartbeat", "worker",
            workerId, "running", "running", "{}", ct);
        await transaction.CommitAsync(ct);
        return Results.Ok(new
        {
            jobId = id,
            status = "running",
            cancellationRequested = false,
            leaseExpiresAt
        });
    }

    private static async Task<IResult> CompleteJobAsync(
        Guid id, CompleteExecutionJobRequest input, HttpContext context,
        IConfiguration config, NpgsqlDataSource db, CancellationToken ct)
    {
        var auth = ValidateWorker(context, config, out var workerId);
        if (auth is not null) return auth;
        var leaseToken = context.Request.Headers["X-FormationAI-Job-Lease"].ToString();
        if (!IsLowerHex(leaseToken, 64))
            return Results.Unauthorized();

        var stdout = input.StdoutSummary ?? "";
        var stderr = input.StderrSummary ?? "";
        if (input.Status is not ("succeeded" or "failed" or "cancelled") ||
            Encoding.UTF8.GetByteCount(stdout) + Encoding.UTF8.GetByteCount(stderr) > MaxOutputBytes ||
            (input.Status == "succeeded" && input.ExitCode != 0) ||
            (input.Status == "failed" && input.ExitCode == 0))
        {
            return Results.ValidationProblem(new Dictionary<string, string[]>
            {
                ["result"] = ["Provide a legal terminal status, matching exit code, and at most 12 KiB of combined output."]
            });
        }

        await using var connection = await db.OpenConnectionAsync(ct);
        await using var transaction = await connection.BeginTransactionAsync(ct);
        var requestHash = HashText(JsonSerializer.Serialize(new
        {
            status = input.Status,
            exitCode = input.ExitCode,
            stdoutSummary = stdout,
            stderrSummary = stderr
        }));
        var completion = await GetCompletionAsync(connection, transaction, id, ct);
        if (completion is null)
            return Results.NotFound(new { message = "Job not found." });
        if (completion.RequestHash is not null)
        {
            var replayMatches = completion.WorkerId == workerId &&
                completion.LeaseTokenHash is not null &&
                FixedTimeEquals(completion.LeaseTokenHash, HashBytes(leaseToken)) &&
                FixedTimeEquals(completion.RequestHash, requestHash);
            if (!replayMatches)
                return Results.Conflict(new { message = "The job already has a different terminal result." });
            await transaction.CommitAsync(ct);
            return Results.Ok(new { jobId = id, status = completion.Status, replayed = true });
        }

        var lease = await GetLeaseAsync(connection, transaction, id, ct);
        if (lease is null)
            return Results.NotFound(new { message = "Job not found." });
        if (!LeaseMatches(lease, workerId, leaseToken))
            return Results.Conflict(new { message = "The job lease is invalid or no longer active." });
        if (!lease.Active)
        {
            await ExpireLeasesAsync(connection, transaction, id, ct);
            await transaction.CommitAsync(ct);
            return Results.Conflict(new { message = "The job lease expired." });
        }
        if ((input.Status == "cancelled") != lease.CancellationRequested)
            return Results.Conflict(new { message = "Cancellation must be requested before a job can finish as cancelled." });

        var nextStatus = input.Status!;
        await using var update = new NpgsqlCommand(
            """
            UPDATE execution_jobs SET status=$2,completed_at=now(),exit_code=$3,
              stdout_summary=$4,stderr_summary=$5,lease_owner=NULL,lease_token_hash=NULL,
              lease_expires_at=NULL,heartbeat_at=now(),
              failure_code=CASE WHEN $2='failed' THEN 'worker_reported_failure' ELSE NULL END
            WHERE id=$1 AND status='running'
            """, connection, transaction);
        update.Parameters.AddWithValue(id);
        update.Parameters.AddWithValue(nextStatus);
        update.Parameters.AddWithValue(input.ExitCode is null ? DBNull.Value : input.ExitCode.Value);
        update.Parameters.AddWithValue(stdout);
        update.Parameters.AddWithValue(stderr);
        if (await update.ExecuteNonQueryAsync(ct) != 1)
            return Results.Conflict(new { message = "The job is no longer running." });
        await using var recordCompletion = new NpgsqlCommand(
            """
            INSERT INTO execution_job_completions(job_id,worker_id,lease_token_hash,request_hash)
            VALUES ($1,$2,$3,$4)
            """, connection, transaction);
        recordCompletion.Parameters.AddWithValue(id);
        recordCompletion.Parameters.AddWithValue(workerId);
        recordCompletion.Parameters.AddWithValue(lease.TokenHash);
        recordCompletion.Parameters.AddWithValue(requestHash);
        await recordCompletion.ExecuteNonQueryAsync(ct);
        await AddEventAsync(connection, transaction, id, nextStatus, "worker",
            workerId, "running", nextStatus,
            JsonSerializer.Serialize(new
            {
                exitCode = input.ExitCode,
                outputHash = HashOutput(stdout, stderr)
            }), ct);
        await transaction.CommitAsync(ct);
        return Results.Ok(new { jobId = id, status = nextStatus });
    }

    private static async Task<bool> IsOwnedJobAsync(
        NpgsqlConnection connection, NpgsqlTransaction transaction,
        Guid id, string ownerId, CancellationToken ct)
    {
        await using var command = new NpgsqlCommand(
            "SELECT EXISTS(SELECT 1 FROM execution_jobs WHERE id=$1 AND owner_id=$2)",
            connection, transaction);
        command.Parameters.AddWithValue(id);
        command.Parameters.AddWithValue(ownerId);
        return (bool)(await command.ExecuteScalarAsync(ct))!;
    }

    private static async Task<ExistingJob?> FindIdempotentJobAsync(
        NpgsqlConnection connection, NpgsqlTransaction transaction,
        string ownerId, string key, CancellationToken ct)
    {
        await using var command = new NpgsqlCommand(
            "SELECT id,request_hash,status FROM execution_jobs WHERE owner_id=$1 AND idempotency_key=$2",
            connection, transaction);
        command.Parameters.AddWithValue(ownerId);
        command.Parameters.AddWithValue(key);
        await using var reader = await command.ExecuteReaderAsync(ct);
        return await reader.ReadAsync(ct)
            ? new ExistingJob(reader.GetGuid(0), reader.GetString(1), reader.GetString(2))
            : null;
    }

    private static async Task AddEventAsync(
        NpgsqlConnection connection, NpgsqlTransaction transaction,
        Guid jobId, string eventType, string actorType, string actorId,
        string? fromState, string? toState, string metadata, CancellationToken ct)
    {
        await using var command = new NpgsqlCommand(
            """
            INSERT INTO execution_job_events(
              id,job_id,event_type,actor_type,actor_id,from_state,to_state,metadata)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8::jsonb)
            """, connection, transaction);
        command.Parameters.AddWithValue(Guid.NewGuid());
        command.Parameters.AddWithValue(jobId);
        command.Parameters.AddWithValue(eventType);
        command.Parameters.AddWithValue(actorType);
        command.Parameters.AddWithValue(actorId);
        command.Parameters.AddWithValue(fromState is null ? DBNull.Value : fromState);
        command.Parameters.AddWithValue(toState is null ? DBNull.Value : toState);
        command.Parameters.AddWithValue(metadata);
        await command.ExecuteNonQueryAsync(ct);
    }

    internal static Task AddMaintenanceEventAsync(
        NpgsqlConnection connection, NpgsqlTransaction transaction,
        Guid jobId, string status, string outputHash, CancellationToken ct) =>
        AddEventAsync(connection, transaction, jobId, "result_redacted", "system",
            "job-retention", status, status,
            JsonSerializer.Serialize(new { outputHash }), ct);

    internal static async Task SweepExpiredLeasesAsync(
        NpgsqlDataSource db, CancellationToken ct)
    {
        await using var connection = await db.OpenConnectionAsync(ct);
        await using var transaction = await connection.BeginTransactionAsync(ct);
        await ExpireLeasesAsync(connection, transaction, null, ct);
        await transaction.CommitAsync(ct);
    }

    private static async Task ExpireLeasesAsync(
        NpgsqlConnection connection, NpgsqlTransaction transaction, Guid? jobId, CancellationToken ct)
    {
        var sql = jobId is null
            ? "SELECT id,lease_owner FROM execution_jobs WHERE status='running' AND lease_expires_at<=now() ORDER BY lease_expires_at LIMIT 100 FOR UPDATE SKIP LOCKED"
            : "SELECT id,lease_owner FROM execution_jobs WHERE id=$1 AND status='running' AND lease_expires_at<=now() FOR UPDATE SKIP LOCKED";
        await using var select = new NpgsqlCommand(sql, connection, transaction);
        if (jobId is not null) select.Parameters.AddWithValue(jobId.Value);
        var expired = new List<(Guid Id, string WorkerId)>();
        await using (var reader = await select.ExecuteReaderAsync(ct))
        {
            while (await reader.ReadAsync(ct))
                expired.Add((reader.GetGuid(0), reader.GetString(1)));
        }

        foreach (var item in expired)
        {
            await using var update = new NpgsqlCommand(
                """
                UPDATE execution_jobs SET status='failed',completed_at=now(),
                  lease_owner=NULL,lease_token_hash=NULL,lease_expires_at=NULL,
                  failure_code='worker_lease_expired'
                WHERE id=$1 AND status='running'
                """, connection, transaction);
            update.Parameters.AddWithValue(item.Id);
            await update.ExecuteNonQueryAsync(ct);
            await AddEventAsync(connection, transaction, item.Id, "lease_expired", "system",
                "job-control-plane", "running", "failed",
                JsonSerializer.Serialize(new
                {
                    workerId = item.WorkerId,
                    failureCode = "worker_lease_expired",
                    outputHash = HashOutput("", "")
                }), ct);
        }
    }

    private static async Task<LeaseSnapshot?> GetLeaseAsync(
        NpgsqlConnection connection, NpgsqlTransaction transaction, Guid id, CancellationToken ct)
    {
        await using var command = new NpgsqlCommand(
            """
            SELECT status,lease_owner,lease_token_hash,COALESCE(lease_expires_at>now(),false),
                   cancel_requested_at IS NOT NULL
            FROM execution_jobs WHERE id=$1 FOR UPDATE
            """, connection, transaction);
        command.Parameters.AddWithValue(id);
        await using var reader = await command.ExecuteReaderAsync(ct);
        if (!await reader.ReadAsync(ct)) return null;
        return new LeaseSnapshot(reader.GetString(0),
            reader.IsDBNull(1) ? "" : reader.GetString(1),
            reader.IsDBNull(2) ? [] : reader.GetFieldValue<byte[]>(2),
            reader.GetBoolean(3), reader.GetBoolean(4));
    }

    private static async Task<CompletionSnapshot?> GetCompletionAsync(
        NpgsqlConnection connection, NpgsqlTransaction transaction, Guid id, CancellationToken ct)
    {
        await using var job = new NpgsqlCommand(
            "SELECT status FROM execution_jobs WHERE id=$1 FOR UPDATE",
            connection, transaction);
        job.Parameters.AddWithValue(id);
        var status = await job.ExecuteScalarAsync(ct) as string;
        if (status is null) return null;

        await using var completion = new NpgsqlCommand(
            """
            SELECT worker_id,lease_token_hash,request_hash
            FROM execution_job_completions WHERE job_id=$1
            """, connection, transaction);
        completion.Parameters.AddWithValue(id);
        await using var reader = await completion.ExecuteReaderAsync(ct);
        if (!await reader.ReadAsync(ct))
            return new CompletionSnapshot(status, null, null, null);
        return new CompletionSnapshot(status, reader.GetString(0),
            reader.GetFieldValue<byte[]>(1), reader.GetString(2));
    }

    private static IResult? ValidateWorker(
        HttpContext context, IConfiguration config, out string workerId)
    {
        workerId = "";
        var expected = config["JOB_WORKER_TOKEN"];
        if (string.IsNullOrEmpty(expected) || expected.Length < 32)
            return Results.Problem(statusCode: 503, title: "Job worker operations are disabled.");
        var supplied = context.Request.Headers["X-FormationAI-Worker-Token"].ToString();
        if (!FixedTimeEquals(expected, supplied))
            return Results.Unauthorized();
        workerId = context.Request.Headers["X-FormationAI-Worker-Id"].ToString();
        return WorkerIdPattern.IsMatch(workerId) ? null : Results.Unauthorized();
    }

    private static bool LeaseMatches(LeaseSnapshot lease, string workerId, string token) =>
        lease.Status == "running" &&
        lease.WorkerId == workerId &&
        FixedTimeEquals(lease.TokenHash, HashBytes(token));

    private static bool FixedTimeEquals(string expected, string supplied) =>
        CryptographicOperations.FixedTimeEquals(HashBytes(expected), HashBytes(supplied));

    private static bool FixedTimeEquals(byte[] expected, byte[] supplied) =>
        CryptographicOperations.FixedTimeEquals(expected, supplied);

    private static bool IsLowerHex(string? value, int length) =>
        value is { Length: var actualLength } && actualLength == length &&
        value.All(character => character is (>= '0' and <= '9') or (>= 'a' and <= 'f'));

    private static byte[] HashBytes(string value) =>
        SHA256.HashData(Encoding.UTF8.GetBytes(value));

    private static string HashText(string value) =>
        Convert.ToHexStringLower(HashBytes(value));

    private static string HashOutput(string stdout, string stderr) =>
        HashText(stdout + "\n" + stderr);

    private sealed record ExistingJob(Guid JobId, string RequestHash, string Status);
    private sealed record CompletionSnapshot(
        string Status, string? WorkerId, byte[]? LeaseTokenHash, string? RequestHash);
    private sealed record LeaseSnapshot(
        string Status, string WorkerId, byte[] TokenHash, bool Active, bool CancellationRequested);
}

sealed class ExecutionJobMaintenanceService(NpgsqlDataSource db, ILogger<ExecutionJobMaintenanceService> logger)
    : BackgroundService
{
    private const int ResultRetentionDays = 30;
    private const int EventRetentionDays = 365;
    private const int BatchSize = 1000;
    private static readonly TimeSpan LeaseSweepInterval = TimeSpan.FromSeconds(5);
    private static readonly TimeSpan RetentionSweepInterval = TimeSpan.FromHours(1);
    private static readonly TimeSpan DatabaseRetryDelay = TimeSpan.FromMinutes(5);

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        var nextLeaseSweep = DateTimeOffset.MinValue;
        var nextRetentionSweep = DateTimeOffset.MinValue;
        while (!stoppingToken.IsCancellationRequested)
        {
            var now = DateTimeOffset.UtcNow;
            if (now >= nextLeaseSweep)
            {
                try
                {
                    await ExecutionJobs.SweepExpiredLeasesAsync(db, stoppingToken);
                    nextLeaseSweep = DateTimeOffset.UtcNow + LeaseSweepInterval;
                }
                catch (NpgsqlException ex) when (!stoppingToken.IsCancellationRequested)
                {
                    logger.LogError(
                        "Execution-job lease sweep failed with {ExceptionType}; retrying in {RetryMinutes} minutes.",
                        ex.GetType().Name, DatabaseRetryDelay.TotalMinutes);
                    nextLeaseSweep = DateTimeOffset.UtcNow + DatabaseRetryDelay;
                }
            }

            if (now >= nextRetentionSweep)
            {
                try
                {
                    await CleanupAsync(stoppingToken);
                    nextRetentionSweep = DateTimeOffset.UtcNow + RetentionSweepInterval;
                }
                catch (NpgsqlException ex) when (!stoppingToken.IsCancellationRequested)
                {
                    logger.LogError(
                        "Execution-job retention cleanup failed with {ExceptionType}; retrying in {RetryMinutes} minutes.",
                        ex.GetType().Name, DatabaseRetryDelay.TotalMinutes);
                    nextRetentionSweep = DateTimeOffset.UtcNow + DatabaseRetryDelay;
                }
            }

            var nextRun = nextLeaseSweep < nextRetentionSweep
                ? nextLeaseSweep
                : nextRetentionSweep;
            var delay = nextRun - DateTimeOffset.UtcNow;
            await Task.Delay(delay > TimeSpan.Zero ? delay : TimeSpan.Zero, stoppingToken);
        }
    }

    private async Task CleanupAsync(CancellationToken ct)
    {
        await using var connection = await db.OpenConnectionAsync(ct);
        await using var transaction = await connection.BeginTransactionAsync(ct);
        var redacted = new List<(Guid Id, string Status, string Stdout, string Stderr)>();
        await using (var select = new NpgsqlCommand(
            """
            SELECT id,status,stdout_summary,stderr_summary FROM execution_jobs
            WHERE status IN ('succeeded','failed','cancelled')
              AND completed_at < now()-make_interval(days => $1)
              AND (stdout_summary<>'' OR stderr_summary<>'')
            ORDER BY completed_at
            LIMIT $2
            FOR UPDATE SKIP LOCKED
            """, connection, transaction))
        {
            select.Parameters.AddWithValue(ResultRetentionDays);
            select.Parameters.AddWithValue(BatchSize);
            await using var reader = await select.ExecuteReaderAsync(ct);
            while (await reader.ReadAsync(ct))
                redacted.Add((reader.GetGuid(0), reader.GetString(1), reader.GetString(2), reader.GetString(3)));
        }

        foreach (var item in redacted)
        {
            var outputHash = HashText(item.Stdout + "\n" + item.Stderr);
            await using var update = new NpgsqlCommand(
                "UPDATE execution_jobs SET stdout_summary='',stderr_summary='' WHERE id=$1",
                connection, transaction);
            update.Parameters.AddWithValue(item.Id);
            await update.ExecuteNonQueryAsync(ct);
            await ExecutionJobs.AddMaintenanceEventAsync(connection, transaction,
                item.Id, item.Status, outputHash, ct);
        }

        var expired = new List<Guid>();
        await using (var select = new NpgsqlCommand(
            """
            SELECT j.id FROM execution_jobs j
            WHERE j.status IN ('succeeded','failed','cancelled')
              AND NOT EXISTS (
                SELECT 1 FROM execution_job_events e
                WHERE e.job_id=j.id AND e.occurred_at>=now()-make_interval(days => $1)
              )
            ORDER BY j.completed_at
            LIMIT $2
            FOR UPDATE SKIP LOCKED
            """, connection, transaction))
        {
            select.Parameters.AddWithValue(EventRetentionDays);
            select.Parameters.AddWithValue(BatchSize);
            await using var reader = await select.ExecuteReaderAsync(ct);
            while (await reader.ReadAsync(ct)) expired.Add(reader.GetGuid(0));
        }

        foreach (var id in expired)
        {
            await using var delete = new NpgsqlCommand(
                "DELETE FROM execution_jobs WHERE id=$1", connection, transaction);
            delete.Parameters.AddWithValue(id);
            await delete.ExecuteNonQueryAsync(ct);
        }

        await transaction.CommitAsync(ct);
        if (redacted.Count > 0 || expired.Count > 0)
            logger.LogInformation("Execution-job retention removed {Redacted} result summaries and {Expired} terminal jobs.",
                redacted.Count, expired.Count);
    }

    private static string HashText(string value) =>
        Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(value)));
}
