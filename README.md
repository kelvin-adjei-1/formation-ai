# FormationAI

FormationAI is an engineering workspace prototype inspired by a human-in-the-loop
AI development workflow. This repository implements the **planning milestone**:
a user submits a task against a pinned fixture repository, reviews a deterministic
mock plan, and records an approval or rejection. Tasks, plan versions, and
decisions are stored in PostgreSQL.

> **Local demo, not an autonomous coding product.** The plan is a template, not
> an AI-generated repository analysis. OpenAI is the intended future provider but
> is not integrated or called. There is no authentication or authorization.
> Decisions cannot trigger code changes, commands, or pull requests. Do not expose
> this stack publicly or use it for sensitive data.

## What you can try

1. Select the included fixture repository and submit a task.
2. Review the mock criteria, assumptions, suggested files and tests, risks,
   pinned commit, and plan fingerprint.
3. Approve or reject the plan. A decision is bound to the displayed version and
   SHA-256 hash; stale or duplicate decisions are rejected.
4. Restart the API and see the task, plan, and decision persist.

Approving the mock is **not** a security gate: a local visitor can make a
decision without signing in. The application cannot execute the plan.

## Run locally

Prerequisites: Docker Desktop running Linux containers and Docker Compose.
The first build needs internet access to container and package registries.
From the `formation-ai` folder in PowerShell:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose --env-file .env -f infra/compose.yaml up --build -d
docker compose --env-file .env -f infra/compose.yaml ps
```

Open http://localhost:4200. Try:

> Add a health endpoint returning a documented status response, with a passing test.

Service health endpoints: http://localhost:5080/health/live,
http://localhost:5080/health/ready and http://localhost:8000/health/live.
All published ports bind to localhost. To stop the stack:

```powershell
docker compose --env-file .env -f infra/compose.yaml down
```

The database volume remains after `down`. Do not use `down -v` unless you
intend to remove all locally saved tasks and decisions.

## Verify

With the stack running and Python 3 available:

```powershell
python tests/e2e/smoke.py
powershell -ExecutionPolicy Bypass -File scripts/check-persistence.ps1
```

The checks create test tasks. The smoke check covers validation, plan hashes,
approval, rejection, stale requests, and concurrent decisions. The persistence
check restarts the API and verifies an approved plan survives. See
[verification](docs/verification.md) for what has actually been run.

## Develop without container builds

The host baseline is Node 22.12+, .NET 10 SDK, and Python 3.13.
Start PostgreSQL with Compose, then run the services in separate terminals:

```powershell
docker compose --env-file .env -f infra/compose.yaml up -d postgres
# Replace the placeholder with POSTGRES_PASSWORD from your local .env.
$env:ConnectionStrings__Database='Host=localhost;Port=5434;Database=formationai;Username=formationai;Password=YOUR_LOCAL_PASSWORD'
dotnet run --project services/api --urls http://127.0.0.1:5080
```

```powershell
cd apps/web
npm ci
npm start
```

The optional orchestrator remains an independent health-only skeleton:

```powershell
python -m venv services/orchestrator/.venv
services/orchestrator/.venv/Scripts/python -m pip install -r services/orchestrator/requirements.txt
services/orchestrator/.venv/Scripts/python -m uvicorn main:app --app-dir services/orchestrator --port 8000
```

## Project layout

```text
apps/web/                  Angular task and plan review interface
services/api/              ASP.NET Core API, planning logic, SQL migrations
services/orchestrator/     FastAPI health-only future agent service
services/runner/           Future execution boundary; intentionally disabled
packages/contracts/        Task, run, plan and decision schemas
infra/                     Local Docker Compose configuration
tests/fixtures/            Small public-safe example repository and Git bundle
tests/e2e/                 Local workflow smoke checks
scripts/                   Persistence verification
docs/                      Architecture, milestone and verification notes
```

The API currently creates mock plans itself; the orchestrator and runner do not
participate. The fixture commit is recorded in `services/api/fixture-commit.txt`.
The bundled fixture is only a future test target and is never executed by the app.

## Roadmap and safety

The next milestone needs real identity/authorization, authenticated internal
communication, validated provider responses, and a reviewed OpenAI adapter.
The later isolated runner, bounded QA/review loop, and approval-bound GitHub
publication are **not implemented**. They require a separate security design,
including worker isolation and server-side authorization, before enabling them.
See [architecture](docs/architecture.md).

For sharing, upload the `formation-ai` folder as the project root. Keep `.env`,
`node_modules`, build outputs, virtual environments, and database volumes out of
the upload; `.gitignore` lists local files to exclude when using Git. Do not add
API keys or repository tokens to the project.
