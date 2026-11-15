using System.Security.Cryptography;
using System.Text;
using Npgsql;

sealed record PreviewRequest(int PlanVersion, string? ArtifactHash, string? BaseCommit);

static class ChangePreview
{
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

    public static void MapChangePreviews(this WebApplication app)
    {
        app.MapGet("/api/runs/{id:guid}/preview", async (Guid id, NpgsqlDataSource db, CancellationToken ct) =>
        {
            await using var command = db.CreateCommand(
                "SELECT c.plan_version,c.plan_hash,c.base_commit,c.diff,c.diff_hash,c.created_at FROM change_previews c JOIN runs r ON r.id=c.run_id JOIN tasks t ON t.id=r.task_id WHERE c.run_id=$1 AND t.owner_id=$2");
            command.Parameters.AddWithValue(id);
            command.Parameters.AddWithValue(LocalAuthentication.OwnerId);
            await using var reader = await command.ExecuteReaderAsync(ct);
            if (!await reader.ReadAsync(ct)) return Results.NotFound(new { message = "No preview exists for this run." });
            return Results.Ok(new { runId = id, planVersion = reader.GetInt32(0), planHash = reader.GetString(1),
                baseCommit = reader.GetString(2), diff = reader.GetString(3), diffHash = reader.GetString(4),
                createdAt = reader.GetDateTime(5), source = "fixture-template" });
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
