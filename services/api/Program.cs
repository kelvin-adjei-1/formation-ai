using Npgsql;
using System.Text.Json;

var builder = WebApplication.CreateBuilder(args);
builder.Services.ConfigureHttpJsonOptions(o => o.SerializerOptions.PropertyNamingPolicy = JsonNamingPolicy.CamelCase);
builder.Services.AddSingleton(_ => NpgsqlDataSource.Create(
    builder.Configuration.GetConnectionString("Database") ?? throw new InvalidOperationException("Set ConnectionStrings__Database.")));
builder.Services.AddExceptionHandler<SafeExceptionHandler>();
builder.Services.AddProblemDetails();
var app = builder.Build();
app.UseExceptionHandler();
var db = app.Services.GetRequiredService<NpgsqlDataSource>();

// Versioned, transactional migrations; advisory lock prevents concurrent startup races.
await using (var connection = await db.OpenConnectionAsync())
await using (var tx = await connection.BeginTransactionAsync())
{
    await using var setup = new NpgsqlCommand("SELECT pg_advisory_xact_lock(70412001); CREATE TABLE IF NOT EXISTS schema_migrations(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());", connection, tx);
    await setup.ExecuteNonQueryAsync();
    foreach (var path in Directory.GetFiles(Path.Combine(AppContext.BaseDirectory, "Migrations"), "*.sql").Order())
    {
        var version = Path.GetFileName(path);
        await using var check = new NpgsqlCommand("SELECT count(*) FROM schema_migrations WHERE version = $1", connection, tx);
        check.Parameters.AddWithValue(version);
        if ((long)(await check.ExecuteScalarAsync())! != 0) continue;
        await using var migration = new NpgsqlCommand(await File.ReadAllTextAsync(path), connection, tx);
        await migration.ExecuteNonQueryAsync();
        await using var record = new NpgsqlCommand("INSERT INTO schema_migrations(version) VALUES ($1)", connection, tx);
        record.Parameters.AddWithValue(version);
        await record.ExecuteNonQueryAsync();
    }
    var fixtureCommit = (await File.ReadAllTextAsync(Path.Combine(AppContext.BaseDirectory, "fixture-commit.txt"))).Trim();
    await using var seed = new NpgsqlCommand("INSERT INTO projects(id,name,repository,base_commit) VALUES ('11111111-1111-4111-8111-111111111111','Fixture API','tests/fixtures/sample-api',$1) ON CONFLICT (id) DO NOTHING", connection, tx);
    seed.Parameters.AddWithValue(fixtureCommit);
    await seed.ExecuteNonQueryAsync();
    await tx.CommitAsync();
}

app.MapGet("/health/live", () => Results.Ok(new { status = "healthy", service = "api" }));
app.MapGet("/health/ready", async (CancellationToken ct) => {
    try { await using var cmd = db.CreateCommand("SELECT 1"); await cmd.ExecuteScalarAsync(ct); return Results.Ok(new { status = "ready" }); }
    catch (NpgsqlException) { return Results.StatusCode(503); }
});
app.MapGet("/api/projects", async (CancellationToken ct) => {
    await using var cmd = db.CreateCommand("SELECT id,name,repository,base_commit FROM projects ORDER BY name");
    await using var reader = await cmd.ExecuteReaderAsync(ct);
    var rows = new List<object>();
    while (await reader.ReadAsync(ct)) rows.Add(new { id=reader.GetGuid(0), name=reader.GetString(1), repository=reader.GetString(2), baseCommit=reader.GetString(3) });
    return Results.Ok(rows);
});
app.MapPost("/api/tasks", async (CreateTask input, CancellationToken ct) => {
    var description = input.Description?.Trim() ?? "";
    if (description.Length < 10 || description.Length > 4000)
        return Results.ValidationProblem(new Dictionary<string,string[]> { ["description"] = ["Enter between 10 and 4000 characters."] });
    await using var conn = await db.OpenConnectionAsync(ct);
    await using var tx = await conn.BeginTransactionAsync(ct);
    await using var project = new NpgsqlCommand("SELECT base_commit FROM projects WHERE id=$1", conn, tx);
    project.Parameters.AddWithValue(input.ProjectId);
    var commit = await project.ExecuteScalarAsync(ct) as string;
    if (commit is null) return Results.NotFound(new { message="Project not found." });
    var taskId=Guid.NewGuid(); var runId=Guid.NewGuid();
    await using var insert = new NpgsqlCommand("INSERT INTO tasks(id,project_id,description) VALUES ($1,$2,$3)", conn, tx);
    insert.Parameters.AddWithValue(taskId); insert.Parameters.AddWithValue(input.ProjectId); insert.Parameters.AddWithValue(description);
    await insert.ExecuteNonQueryAsync(ct);
    await using var run = new NpgsqlCommand("INSERT INTO runs(id,task_id,base_commit,status) VALUES ($1,$2,$3,'AwaitingPlanApproval')", conn, tx);
    run.Parameters.AddWithValue(runId); run.Parameters.AddWithValue(taskId); run.Parameters.AddWithValue(commit);
    await run.ExecuteNonQueryAsync(ct);
    await Planning.CreatePlanAsync(conn, tx, runId, description, ct);
    await tx.CommitAsync(ct);
    return Results.Created($"/api/runs/{runId}", new { taskId,runId,status="AwaitingPlanApproval" });
});
app.MapGet("/api/tasks", async (CancellationToken ct) => {
    await using var cmd = db.CreateCommand("SELECT t.id,r.id,t.description,r.status,t.created_at FROM tasks t JOIN runs r ON r.task_id=t.id ORDER BY t.created_at DESC LIMIT 100");
    await using var reader = await cmd.ExecuteReaderAsync(ct); var rows=new List<object>();
    while(await reader.ReadAsync(ct)) rows.Add(new { taskId=reader.GetGuid(0), runId=reader.GetGuid(1), description=reader.GetString(2), status=reader.GetString(3), createdAt=reader.GetDateTime(4) });
    return Results.Ok(rows);
});
app.MapGet("/api/runs/{id:guid}", async (Guid id, CancellationToken ct) => {
    await using var cmd = db.CreateCommand("SELECT r.id,r.task_id,r.status,r.base_commit,r.revision_count,t.description,r.created_at FROM runs r JOIN tasks t ON t.id=r.task_id WHERE r.id=$1");
    cmd.Parameters.AddWithValue(id); await using var r = await cmd.ExecuteReaderAsync(ct);
    return await r.ReadAsync(ct) ? Results.Ok(new { runId=r.GetGuid(0),taskId=r.GetGuid(1),status=r.GetString(2),baseCommit=r.GetString(3),revisionCount=r.GetInt32(4),description=r.GetString(5),createdAt=r.GetDateTime(6) }) : Results.NotFound();
});
app.MapPlanning();
app.Run();
record CreateTask(Guid ProjectId, string? Description);
sealed class SafeExceptionHandler(ILogger<SafeExceptionHandler> logger) : Microsoft.AspNetCore.Diagnostics.IExceptionHandler
{
    public async ValueTask<bool> TryHandleAsync(HttpContext context, Exception exception, CancellationToken ct)
    {
        logger.LogError("Request failed ({ExceptionType}); trace {TraceId}", exception.GetType().Name, context.TraceIdentifier);
        context.Response.StatusCode=500;
        await context.Response.WriteAsJsonAsync(new { title="Request could not be completed.",status=500,traceId=context.TraceIdentifier }, ct);
        return true;
    }
}
