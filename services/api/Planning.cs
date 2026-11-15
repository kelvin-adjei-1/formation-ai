using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Npgsql;

/// <summary>A decision on the exact plan currently displayed for a run.</summary>
sealed record PlanDecisionRequest(int PlanVersion, string? ArtifactHash, string? BaseCommit, bool? Approved);

/// <summary>A validated planning artifact returned by the planning service.</summary>
sealed record MockPlan(
    string Source, string UserStory, string[] AcceptanceCriteria, string[] Assumptions,
    string[] ProposedFiles, string[] ProposedTests, string[] Risks, string ExecutionBudget);

static class Planning
{
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web);

    public static async Task<MockPlan> GenerateAsync(HttpClient client, IConfiguration config,
        string description, string commit, CancellationToken ct)
    {
        var token = config["INTERNAL_PLANNER_TOKEN"];
        var address = config["PLANNER_URL"];
        if (string.IsNullOrEmpty(token) || token.Length < 32 || string.IsNullOrEmpty(address))
            throw new InvalidOperationException("Set PLANNER_URL and an INTERNAL_PLANNER_TOKEN of at least 32 characters.");
        using var request = new HttpRequestMessage(HttpMethod.Post, new Uri(new Uri(address), "/internal/plan"));
        request.Headers.Add("X-Internal-Token", token);
        request.Content = JsonContent.Create(new { description, base_commit = commit });
        using var response = await client.SendAsync(request, ct);
        response.EnsureSuccessStatusCode();
        var plan = await response.Content.ReadFromJsonAsync<MockPlan>(JsonOptions, ct);
        static bool ValidList(string[]? list, bool required) => list is not null &&
            list.Length <= 12 && (!required || list.Length > 0) &&
            list.All(item => !string.IsNullOrWhiteSpace(item) && item.Length <= 4000);
        if (plan is null || plan.Source is not ("openai" or "deterministic-mock") ||
            string.IsNullOrWhiteSpace(plan.UserStory) || plan.UserStory.Length > 5000 ||
            string.IsNullOrWhiteSpace(plan.ExecutionBudget) || plan.ExecutionBudget.Length > 2000 ||
            !ValidList(plan.AcceptanceCriteria, true) || !ValidList(plan.Assumptions, false) ||
            !ValidList(plan.ProposedFiles, false) || !ValidList(plan.ProposedTests, false) ||
            !ValidList(plan.Risks, false))
            throw new InvalidOperationException("The planning service returned an invalid plan.");
        return plan;
    }

    public static async Task CreatePlanAsync(NpgsqlConnection connection, NpgsqlTransaction transaction,
        Guid runId, string commit, MockPlan plan, CancellationToken ct)
    {
        var json = JsonSerializer.Serialize(plan, JsonOptions);
        var hash = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(json)));

        await using var command = new NpgsqlCommand(
            "INSERT INTO plan_versions(id,run_id,version,content,artifact_hash,base_commit) VALUES ($1,$2,1,$3,$4,$5)", connection, transaction);
        command.Parameters.AddWithValue(Guid.NewGuid());
        command.Parameters.AddWithValue(runId);
        command.Parameters.AddWithValue(json);
        command.Parameters.AddWithValue(hash);
        command.Parameters.AddWithValue(commit);
        await command.ExecuteNonQueryAsync(ct);
    }

    public static void MapPlanning(this WebApplication app)
    {
        app.MapGet("/api/runs/{id:guid}/plan", async (Guid id, NpgsqlDataSource db, CancellationToken ct) =>
        {
            await using var command = db.CreateCommand(
                "SELECT p.version,p.artifact_hash,p.content,r.status,p.base_commit FROM plan_versions p JOIN runs r ON r.id=p.run_id JOIN tasks t ON t.id=r.task_id WHERE p.run_id=$1 AND t.owner_id=$2 ORDER BY p.version DESC LIMIT 1");
            command.Parameters.AddWithValue(id);
            command.Parameters.AddWithValue(LocalAuthentication.OwnerId);
            await using var reader = await command.ExecuteReaderAsync(ct);
            if (!await reader.ReadAsync(ct)) return Results.NotFound(new { message = "No plan exists for this run." });
            var contentJson = reader.GetString(2);
            using var content = JsonDocument.Parse(contentJson);
            return Results.Ok(new { runId = id, version = reader.GetInt32(0), artifactHash = reader.GetString(1),
                content = content.RootElement.Clone(), contentJson, status = reader.GetString(3), baseCommit = reader.GetString(4) });
        }).WithName("GetRunPlan").WithSummary("Get the latest immutable plan for a run").RequireAuthorization();

        app.MapPost("/api/runs/{id:guid}/plan-approval", async (Guid id, PlanDecisionRequest input, NpgsqlDataSource db, CancellationToken ct) =>
        {
            if (input.PlanVersion < 1 || input.ArtifactHash is null ||
                input.ArtifactHash.Length != 64 || input.ArtifactHash.Any(c => !Uri.IsHexDigit(c)) ||
                input.BaseCommit is null || input.BaseCommit.Length != 40 || input.BaseCommit.Any(c => !Uri.IsHexDigit(c)) || input.Approved is null)
                return Results.ValidationProblem(new Dictionary<string, string[]> {
                    ["decision"] = ["Provide a plan version, its hash, its base commit, and an approval decision."] });

            await using var connection = await db.OpenConnectionAsync(ct);
            await using var transaction = await connection.BeginTransactionAsync(ct);
            await using var select = new NpgsqlCommand(
                "SELECT r.status,p.version,p.artifact_hash,p.base_commit,r.base_commit FROM runs r JOIN tasks t ON t.id=r.task_id LEFT JOIN LATERAL (SELECT version,artifact_hash,base_commit FROM plan_versions WHERE run_id=r.id ORDER BY version DESC LIMIT 1) p ON true WHERE r.id=$1 AND t.owner_id=$2 FOR UPDATE OF r", connection, transaction);
            select.Parameters.AddWithValue(id);
            select.Parameters.AddWithValue(LocalAuthentication.OwnerId);
            await using var reader = await select.ExecuteReaderAsync(ct);
            if (!await reader.ReadAsync(ct)) return Results.NotFound(new { message = "Run not found." });
            var status = reader.GetString(0);
            var version = reader.IsDBNull(1) ? 0 : reader.GetInt32(1);
            var hash = reader.IsDBNull(2) ? "" : reader.GetString(2);
            var planCommit = reader.IsDBNull(3) ? "" : reader.GetString(3);
            var runCommit = reader.GetString(4);
            await reader.DisposeAsync();
            if (status != "AwaitingPlanApproval" || version != input.PlanVersion ||
                !string.Equals(hash, input.ArtifactHash, StringComparison.Ordinal) ||
                !string.Equals(planCommit, input.BaseCommit, StringComparison.Ordinal) ||
                !string.Equals(planCommit, runCommit, StringComparison.Ordinal))
                return Results.Conflict(new { message = "The plan or its status changed. Refresh before deciding." });

            var nextStatus = input.Approved.Value ? "PlanApproved" : "PlanRejected";
            await using var insert = new NpgsqlCommand(
                "INSERT INTO approvals(id,run_id,gate,artifact_hash,actor_id,approved,plan_version,base_commit) VALUES ($1,$2,'Implementation',$3,$4,$5,$6,$7)", connection, transaction);
            insert.Parameters.AddWithValue(Guid.NewGuid());
            insert.Parameters.AddWithValue(id);
            insert.Parameters.AddWithValue(hash);
            insert.Parameters.AddWithValue(LocalAuthentication.OwnerId);
            insert.Parameters.AddWithValue(input.Approved.Value);
            insert.Parameters.AddWithValue(version);
            insert.Parameters.AddWithValue(planCommit);
            await insert.ExecuteNonQueryAsync(ct);
            await using var update = new NpgsqlCommand("UPDATE runs SET status=$2 WHERE id=$1", connection, transaction);
            update.Parameters.AddWithValue(id);
            update.Parameters.AddWithValue(nextStatus);
            await update.ExecuteNonQueryAsync(ct);
            await transaction.CommitAsync(ct);
            return Results.Ok(new { runId = id, planVersion = version, status = nextStatus });
        }).WithName("DecideRunPlan").WithSummary("Record a local decision against the current plan version and hash").RequireAuthorization();
    }
}
