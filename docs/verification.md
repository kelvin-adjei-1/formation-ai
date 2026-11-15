# Verification record

## Earlier planning demo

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

### Limitations at that time

At that time identity and authorization, OpenAI calls, repository analysis or modification,
isolated execution, agent/QA/reviewer workflows, PR publication, and the full
security and acceptance suite in the original plan. The decision feature is
for an unauthenticated local demo and must not be used as an execution gate.

Smoke and persistence checks create sample records in the local database.
The database volume is retained across normal `docker compose down`.

### Hosted PostgreSQL check

On November 15, 2026, the optional Neon Compose override was tested against
a newly created, empty database on an isolated development branch. The API
connected over TLS, applied its migrations, and passed the workflow smoke and
restart-persistence checks. These checks created sample records in that
database. Existing local Docker data was not copied.

## Local authenticated planning

Checked November 15, 2026 against a separate Docker Compose project with its
own PostgreSQL volume and the deterministic mock provider:

- API and Angular builds succeeded.
- Unauthenticated API and internal planner requests were rejected.
- Local sign-in, task creation, decision, stale version/hash/commit, duplicate
  and concurrent decisions passed the smoke suite.
- An anonymous legacy task remained in the test database but was inaccessible
  through the authenticated API.
- A simulated missing OpenAI key produced a 502 and did not save a task.
- Fixture pinning and the OpenAI adapter's success and invalid-output paths were
  tested using stubbed HTTP responses; no external model call was made.
- An authenticated approved plan survived an API restart.
- Browser check: sign in, create and review a mock plan, approve, and sign out.

Live OpenAI generation has not been verified without a configured key and an
authorized external request. The new migrations have not been applied to the
existing Neon development database during this check. Repository execution and
publication remain disabled.
