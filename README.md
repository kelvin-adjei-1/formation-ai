# FormationAI

FormationAI is a local engineering workspace prototype. It accepts a task for
one pinned fixture repository, produces a structured plan using a mock or
OpenAI, records the local user's decision, and can display a fixed example
change preview. PostgreSQL stores the tasks, plans, decisions, and previews.

**Local development only.** A single shared workspace password protects this
prototype; it is not a multi-user identity system. It is not safe for public
deployment. A plan approval does not authorize execution. A separate approval
is required even for the fixed fixture demonstration; task-generated edits,
arbitrary test execution, and publication are not supported.

## Set up the workspace

Prerequisites: Docker Desktop running Linux containers, Docker Compose, and
internet access for the initial image build. In PowerShell, from this folder:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
powershell -ExecutionPolicy Bypass -File scripts/setup-planning.ps1
docker compose --env-file .env --env-file .env.phase2 -f infra/compose.yaml up --build -d
```

The setup script asks for a local password and optionally an OpenAI API key,
and generates separate planner and worker tokens.
Leave the key blank for a deterministic mock; to use OpenAI, provide a key and
model ID. The script creates an ignored `.env.phase2` file; it will not
overwrite an existing file. Never commit or share it. Guard access to it on
your computer because it contains the password and service credentials.
The Compose stack refuses to start if the generated worker token is missing.

Open http://localhost:4200 and sign in with the password you chose. Submit a
task, inspect the plan's source and pinned commit, and approve or reject it.
For an approved plan, select **Create example preview** to see a saved diff.
The fixed example adds a health route and a test to the bundled fixture; it is
not generated from the task or plan and may not meet the request. It is never
applied by the API or executed automatically. Review the diff and its hash,
then select **Approve exact preview** to authorize only that immutable fixture
patch. As a bounded demonstration, the local operator may then run it and the
fixture tests inside a restricted, disposable container; this does not execute
task-generated code. Preview creation uses no OpenAI request.
The fixture context and task are sent to OpenAI when that provider is enabled.
Use only public-safe, non-sensitive inputs, and be aware that OpenAI usage can
incur charges. Verify generated output yourself. The mock never calls OpenAI.
Recording a decision does not start execution automatically.

Old anonymous tasks are deliberately left in the database with no owner and are
not visible after sign-in. They are not automatically assigned to this user.

To stop the local stack without removing the data volume:

```powershell
docker compose --env-file .env --env-file .env.phase2 -f infra/compose.yaml down
```

Do not use `down -v` unless you intend to delete local data.

## Neon PostgreSQL

The optional [Neon](https://neon.com/pricing) free plan can host the database.
Create a separate development branch and an empty database. Obtain the branch's
direct connection details and put the Npgsql connection string in an ignored
`.env.neon` file:

```text
NEON_CONNECTION_STRING='Host=YOUR_DIRECT_HOST;Database=YOUR_DATABASE;Username=YOUR_ROLE;Password=YOUR_PASSWORD;SSL Mode=VerifyFull'
```

The role needs permission to run migrations. Protect this file like a password.
Start the app with:

```powershell
docker compose --env-file .env --env-file .env.neon --env-file .env.phase2 -f infra/compose.yaml -f infra/compose.neon.yaml up --build -d api web orchestrator
```

The API applies versioned migrations at startup. Existing anonymous data is
preserved but inaccessible; migration `003_task_ownership.sql` adds the owner
column without assigning an owner. Switching databases does not copy data. A
database owner credential is acceptable only for local prototyping; use
separate least-privilege application and migration roles for shared use.

To switch back to local PostgreSQL:

```powershell
docker compose --env-file .env --env-file .env.phase2 -f infra/compose.yaml up -d api web orchestrator
```

## Verify

With the stack running and Python 3 available, set `LOCAL_LOGIN_PASSWORD` in
your current PowerShell session to the same local password, then run:

```powershell
python tests/e2e/smoke.py
python tests/e2e/test_preview.py
python tests/e2e/test_runner.py
python tests/e2e/test_runner_integration.py
powershell -ExecutionPolicy Bypass -File scripts/check-persistence.ps1
```

For Neon, add `-Neon` to the persistence script. These commands create test
records; the API and orchestrator should be running with the mock provider.
The preview suite needs Git, and the runner integration also requires Docker
Desktop and PowerShell.
The API restarts during the
persistence check and invalidates local sessions. Review
[verification](docs/verification.md) for what has actually been tested.

To run the fixed approved preview in the restricted container, set
`LOCAL_LOGIN_PASSWORD` in the current PowerShell session and run:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run-approved-preview.ps1 -RunId <run-id>
```

First approve the exact preview in the plan review UI. The launcher checks the
saved execution approval and refuses an unapproved or rejected preview. This is
an operator-invoked fixture demonstration only. It accepts no task-generated
patch and does not modify the host repository or publish changes.

## Project layout

```text
apps/web/                  Angular sign-in, task form, plan and diff review
services/api/              ASP.NET Core control plane and SQL migrations
services/orchestrator/     Authenticated mock/OpenAI planning service
services/runner/           Restricted fixed-preview execution demonstration
packages/contracts/        Task, run, plan and decision schemas
infra/                     Local and optional Neon Compose configuration
tests/fixtures/            Public-safe example repository and Git bundle
tests/e2e/                 Workflow smoke checks
scripts/                   Local setup and persistence checks
docs/                      Architecture, phase checklists, and verification
```

The planner reads only three allowlisted files from the bundled fixture at the
pinned commit. It never writes to the fixture or executes its code. The API
authenticates calls to the planner with an internal token. The code-writing
runner, QA/review loop, and pull-request publishing are not implemented. The
preview template is pinned to one commit; changing the fixture baseline
requires updating and validating the template before previews can resume.

See [Phase 1](docs/phase-1-checklist.md) for the completed local demonstration
and [Phase 2](docs/phase-2-checklist.md) for the secure execution foundation
required before enabling generated-code execution.

Before sharing the project, exclude `.env`, `.env.neon`, `.env.phase2`, build
outputs, dependencies, and database volumes. Do not put keys in source control.
