# Verification record

Checked November 15, 2026 on Windows with Docker Desktop, Node 22.12.0,
.NET SDK 10.0.302, and Python.

## Passed

- `dotnet build services/api --no-restore`: zero warnings and errors.
- `npm run build` in `apps/web`: Angular production build succeeded.
- `docker compose --env-file .env -f infra/compose.yaml config --quiet`.
- `docker compose --env-file .env -f infra/compose.yaml up --build -d`:
  the database, API, orchestrator, and web containers started.
- `python tests/e2e/smoke.py`: task input validation, plan retrieval and
  fingerprint, approval, rejection, stale and duplicate decisions, and
  concurrent decisions.
- `powershell -ExecutionPolicy Bypass -File scripts/check-persistence.ps1`:
  a task, mock plan, and approval survived an API restart.
- Browser check: created the sample task, reviewed its mock plan, approved it,
  and observed the approved status.
- Fixture unit tests: two passed. Contract JSON files parse successfully.

## Not implemented or verified

Identity and authorization, OpenAI calls, repository analysis or modification,
isolated execution, agent/QA/reviewer workflows, PR publication, and the full
security and acceptance suite in the original plan. The decision feature is
for an unauthenticated local demo and must not be used as an execution gate.

Smoke and persistence checks create sample records in the local database.
The database volume is retained across normal `docker compose down`.

## Hosted PostgreSQL check

On November 15, 2026, the optional Neon Compose override was tested against
a newly created, empty database on an isolated development branch. The API
connected over TLS, applied its migrations, and passed the workflow smoke and
restart-persistence checks. These checks created sample records in that
database. Existing local Docker data was not copied.
