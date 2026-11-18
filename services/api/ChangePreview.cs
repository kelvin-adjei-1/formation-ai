using System.Security.Cryptography;
using System.Text;
using Npgsql;

sealed record PreviewRequest(int PlanVersion, string? ArtifactHash, string? BaseCommit);
sealed record PreviewApprovalRequest(string? ArtifactHash, string? BaseCommit, bool? Approved);

static class ChangePreview
{
    internal const int MaxPatchBytes = 64 * 1024;
    private const string FixtureCommit = "f580fac0b410b9e143ad17afefcb4731a9b7e667";
    private static readonly Guid FixtureProject = Guid.Parse("11111111-1111-4111-8111-111111111111");
    private const string DiffTemplate = """
        diff --git a/app.py b/app.py
        --- a/app.py
        +++ b/app.py
        @@ -1,4 +1,6 @@
         def route(path: str) -> tuple[int, dict]:
        +    if path == "/health":
        +        return 200, {"status": "healthy"}
             if path == "/":
                 return 200, {"name": "FormationAI fixture"}
             return 404, {"error": "Not found"}
        diff --git a/tests/test_app.py b/tests/test_app.py
        --- a/tests/test_app.py
        +++ b/tests/test_app.py
        @@ -8,2 +8,5 @@ class RouteTests(unittest.TestCase):
        +    def test_health(self):
        +        self.assertEqual(route("/health"), (200, {"status": "healthy"}))
        +
             def test_unknown(self):
                 self.assertEqual(route("/missing")[0], 404)

        """;
    private static readonly string Diff = DiffTemplate.Replace("\r\n", "\n");
    private static readonly string DiffHash = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(Diff)));

    internal static bool IsValidArtifact(string? diff, string hash) =>
        diff is not null && Encoding.UTF8.GetByteCount(diff) <= MaxPatchBytes &&
        Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(diff))) == hash;

    public static void MapChangePreviews(this WebApplication app)
    {
        app.MapGet("/api/runs/{id:guid}/preview", async (Guid id, NpgsqlDataSource db, CancellationToken ct) =>
        {
            await using var command = db.CreateCommand(
                """
                SELECT c.plan_version,c.plan_hash,c.base_commit,
                  CASE WHEN octet_length(c.diff) <= $3 THEN c.diff END,c.diff_hash,c.created_at,
                  (SELECT CASE WHEN a.approved THEN 'Approved' ELSE 'Rejected' END
                   FROM approvals a WHERE a.run_id=c.run_id AND a.gate='Execution'
                     AND a.actor_id=$2 AND a.artifact_hash=c.diff_hash
                     AND a.project_id=t.project_id AND a.plan_version=c.plan_version
                     AND a.base_commit=c.base_commit
                     AND c.plan_version=(SELECT max(p.version) FROM plan_versions p WHERE p.run_id=c.run_id)
                     AND EXISTS (SELECT 1 FROM plan_versions p WHERE p.run_id=c.run_id
                       AND p.version=c.plan_version AND p.artifact_hash=c.plan_hash
                       AND p.base_commit=c.base_commit)
                     AND r.status='PlanApproved'
                     AND r.base_commit=c.base_commit
                     AND project.base_commit=c.base_commit LIMIT 1)
                FROM change_previews c JOIN runs r ON r.id=c.run_id
                JOIN tasks t ON t.id=r.task_id
                JOIN projects project ON project.id=t.project_id
                WHERE c.run_id=$1 AND t.owner_id=$2
                """);
            command.Parameters.AddWithValue(id);
            command.Parameters.AddWithValue(LocalAuthentication.OwnerId);
            command.Parameters.AddWithValue(MaxPatchBytes);
            await using var reader = await command.ExecuteReaderAsync(ct);
            if (!await reader.ReadAsync(ct)) return Results.NotFound(new { message = "No preview exists for this run." });
            var diff = reader.IsDBNull(3) ? null : reader.GetString(3);
            if (!IsValidArtifact(diff, reader.GetString(4)))
                return Results.Conflict(new { message = "The stored preview is invalid. Create a new plan." });
            string? executionApproval = reader.IsDBNull(6) ? null : reader.GetString(6);
            return Results.Ok(new { runId = id, planVersion = reader.GetInt32(0), planHash = reader.GetString(1),
                baseCommit = reader.GetString(2), diff, diffHash = reader.GetString(4),
                createdAt = reader.GetDateTime(5), source = "fixture-template", executionApproval });
        }).RequireAuthorization();

        app.MapPost("/api/runs/{id:guid}/preview-approval", async (Guid id, PreviewApprovalRequest input, NpgsqlDataSource db, CancellationToken ct) =>
        {
            if (input.ArtifactHash is null || input.ArtifactHash.Length != 64 ||
                input.ArtifactHash.Any(c => c is not (>= '0' and <= '9') and not (>= 'a' and <= 'f')) ||
                input.BaseCommit is null || input.BaseCommit.Length != 40 ||
                input.BaseCommit.Any(c => c is not (>= '0' and <= '9') and not (>= 'a' and <= 'f')) ||
                input.Approved is null)
                return Results.ValidationProblem(new Dictionary<string, string[]> {
                    ["approval"] = ["Provide the exact preview hash, base commit, and approval decision."] });

            await using var connection = await db.OpenConnectionAsync(ct);
            await using var transaction = await connection.BeginTransactionAsync(ct);
            await using var select = new NpgsqlCommand("""
                SELECT r.status,r.base_commit,t.project_id,project.base_commit,
                       c.plan_version,c.plan_hash,c.base_commit,c.diff_hash,
                       p.version,p.artifact_hash,p.base_commit,
                       EXISTS (SELECT 1 FROM approvals a WHERE a.run_id=r.id
                         AND a.gate='Implementation' AND a.approved
                         AND a.actor_id=$2 AND a.plan_version=c.plan_version
                         AND a.artifact_hash=c.plan_hash AND a.base_commit=c.base_commit),
                       EXISTS (SELECT 1 FROM approvals a WHERE a.run_id=r.id
                         AND a.gate='Execution' AND a.artifact_hash=c.diff_hash),
                       CASE WHEN octet_length(c.diff) <= $3 THEN c.diff END
                FROM runs r JOIN tasks t ON t.id=r.task_id
                JOIN projects project ON project.id=t.project_id
                JOIN change_previews c ON c.run_id=r.id
                LEFT JOIN LATERAL (SELECT version,artifact_hash,base_commit FROM plan_versions
                  WHERE run_id=r.id ORDER BY version DESC LIMIT 1) p ON true
                WHERE r.id=$1 AND t.owner_id=$2
                FOR UPDATE OF r FOR SHARE OF project,c,t
                """, connection, transaction);
            select.Parameters.AddWithValue(id);
            select.Parameters.AddWithValue(LocalAuthentication.OwnerId);
            select.Parameters.AddWithValue(MaxPatchBytes);
            await using var reader = await select.ExecuteReaderAsync(ct);
            if (!await reader.ReadAsync(ct)) return Results.NotFound(new { message = "Preview not found." });
            var status = reader.GetString(0);
            var runCommit = reader.GetString(1);
            var projectId = reader.GetGuid(2);
            var projectCommit = reader.GetString(3);
            var previewPlanVersion = reader.GetInt32(4);
            var previewPlanHash = reader.GetString(5);
            var previewCommit = reader.GetString(6);
            var previewHash = reader.GetString(7);
            var hasCurrentPlan = !reader.IsDBNull(8) && !reader.IsDBNull(9) && !reader.IsDBNull(10) &&
                reader.GetInt32(8) == previewPlanVersion &&
                reader.GetString(9) == previewPlanHash &&
                reader.GetString(10) == previewCommit;
            var hasPlanApproval = reader.GetBoolean(11);
            var hasExecutionDecision = reader.GetBoolean(12);
            var previewDiff = reader.IsDBNull(13) ? null : reader.GetString(13);
            await reader.DisposeAsync();

            if (status != "PlanApproved" || runCommit != projectCommit ||
                previewCommit != runCommit || input.BaseCommit != previewCommit ||
                input.ArtifactHash != previewHash || !IsValidArtifact(previewDiff, previewHash) ||
                !hasCurrentPlan || !hasPlanApproval)
                return Results.Conflict(new { message = "The preview, project baseline, or plan approval changed. Refresh before deciding." });
            if (hasExecutionDecision)
                return Results.Conflict(new { message = "A decision for this exact preview has already been recorded." });

            await using var insert = new NpgsqlCommand("""
                INSERT INTO approvals(id,run_id,gate,artifact_hash,actor_id,approved,plan_version,base_commit,project_id)
                VALUES ($1,$2,'Execution',$3,$4,$5,$6,$7,$8)
                ON CONFLICT (run_id,artifact_hash) WHERE gate='Execution' DO NOTHING
                """, connection, transaction);
            insert.Parameters.AddWithValue(Guid.NewGuid());
            insert.Parameters.AddWithValue(id);
            insert.Parameters.AddWithValue(previewHash);
            insert.Parameters.AddWithValue(LocalAuthentication.OwnerId);
            insert.Parameters.AddWithValue(input.Approved.Value);
            insert.Parameters.AddWithValue(previewPlanVersion);
            insert.Parameters.AddWithValue(previewCommit);
            insert.Parameters.AddWithValue(projectId);
            if (await insert.ExecuteNonQueryAsync(ct) == 0)
                return Results.Conflict(new { message = "A decision for this exact preview has already been recorded." });
            await transaction.CommitAsync(ct);
            return Results.Ok(new {
                runId = id,
                artifactHash = previewHash,
                decision = input.Approved.Value ? "Approved" : "Rejected"
            });
        }).RequireAuthorization();

        app.MapPost("/api/runs/{id:guid}/preview", async (Guid id, PreviewRequest input, NpgsqlDataSource db, CancellationToken ct) =>
        {
            if (input.PlanVersion < 1 || input.ArtifactHash is null || input.ArtifactHash.Length != 64 ||
                input.ArtifactHash.Any(c => !Uri.IsHexDigit(c)) || input.BaseCommit is null ||
                input.BaseCommit.Length != 40 || input.BaseCommit.Any(c => !Uri.IsHexDigit(c)))
                return Results.ValidationProblem(new Dictionary<string, string[]> {
                    ["preview"] = ["Provide the approved plan version, hash, and base commit."] });

            await using var connection = await db.OpenConnectionAsync(ct);
            await using var transaction = await connection.BeginTransactionAsync(ct);
            await using var select = new NpgsqlCommand("""
                SELECT r.status,r.base_commit,t.project_id,project.base_commit,p.version,p.artifact_hash,p.base_commit,
                       EXISTS (SELECT 1 FROM approvals a WHERE a.run_id=r.id AND a.gate='Implementation'
                         AND a.approved AND a.actor_id=$2 AND a.plan_version=p.version
                         AND a.artifact_hash=p.artifact_hash AND a.base_commit=p.base_commit)
                FROM runs r JOIN tasks t ON t.id=r.task_id JOIN projects project ON project.id=t.project_id
                LEFT JOIN LATERAL (SELECT version,artifact_hash,base_commit FROM plan_versions
                  WHERE run_id=r.id ORDER BY version DESC LIMIT 1) p ON true
                WHERE r.id=$1 AND t.owner_id=$2 FOR UPDATE OF r FOR SHARE OF project
                """, connection, transaction);
            select.Parameters.AddWithValue(id);
            select.Parameters.AddWithValue(LocalAuthentication.OwnerId);
            await using var reader = await select.ExecuteReaderAsync(ct);
            if (!await reader.ReadAsync(ct)) return Results.NotFound(new { message = "Run not found." });
            var valid = reader.GetString(0) == "PlanApproved" && reader.GetString(1) == FixtureCommit &&
                reader.GetGuid(2) == FixtureProject && reader.GetString(3) == FixtureCommit &&
                !reader.IsDBNull(4) && reader.GetInt32(4) == input.PlanVersion &&
                reader.GetString(5) == input.ArtifactHash && !reader.IsDBNull(6) &&
                reader.GetString(6) == input.BaseCommit && input.BaseCommit == FixtureCommit && reader.GetBoolean(7);
            await reader.DisposeAsync();
            if (!valid) return Results.Conflict(new { message = "An unchanged, approved fixture plan is required. Refresh the plan." });

            await using var insert = new NpgsqlCommand("""
                INSERT INTO change_previews(run_id,plan_version,plan_hash,base_commit,diff,diff_hash)
                VALUES ($1,$2,$3,$4,$5,$6) ON CONFLICT (run_id) DO NOTHING
                """, connection, transaction);
            insert.Parameters.AddWithValue(id);
            insert.Parameters.AddWithValue(input.PlanVersion);
            insert.Parameters.AddWithValue(input.ArtifactHash);
            insert.Parameters.AddWithValue(input.BaseCommit);
            insert.Parameters.AddWithValue(Diff);
            insert.Parameters.AddWithValue(DiffHash);
            await insert.ExecuteNonQueryAsync(ct);
            await using var existing = new NpgsqlCommand(
                "SELECT plan_version,plan_hash,base_commit FROM change_previews WHERE run_id=$1", connection, transaction);
            existing.Parameters.AddWithValue(id);
            await using var saved = await existing.ExecuteReaderAsync(ct);
            if (!await saved.ReadAsync(ct) || saved.GetInt32(0) != input.PlanVersion ||
                saved.GetString(1) != input.ArtifactHash || saved.GetString(2) != input.BaseCommit)
                return Results.Conflict(new { message = "A preview already exists for a different plan." });
            await saved.DisposeAsync();
            await transaction.CommitAsync(ct);
            return Results.Ok(new { message = "Preview available." });
        }).RequireAuthorization();
    }
}
