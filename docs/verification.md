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

## Phase 2 verification: November 15, 2026

The current source was tested using a separate Compose project and a disposable
local PostgreSQL volume; the existing Neon database was not changed.

- API build and Angular production build: passed.
- Mock-provider API smoke suite: passed, including validation, authentication,
  plan hash, approval, rejection, stale inputs, and concurrent decisions.
- Fixture and stubbed OpenAI adapter tests: 3 passed.
- Three additional API journeys: 3 passed after resetting the local login rate
  limiter. The first attempt hit HTTP 429 because earlier tests had consumed
  the shared login quota; a restart reset the test limiter before retry.
- Browser: signed in, created and approved a mock plan, and observed the
  approved state. This was an interactive browser check, not an automated
  Playwright test suite.
- With user approval, one live OpenAI request generated a structured plan
  with four acceptance criteria for the pinned public fixture. Approval was
  recorded, and the plan and decision survived an API restart.

Remaining gaps: the Phase 2 migrations and live planning flow were not verified
against the existing Neon database in this run. Tests do not establish
production-grade security, multi-user isolation, or readiness for code execution.

## Fixture preview verification: November 15, 2026

The preview was tested on a disposable local Compose stack using the mock
planner; the existing database and application were not modified.

- API and Angular builds passed. Angular assets use content-hashed filenames.
- Existing API smoke suite and three stubbed planner tests passed.
- `tests/e2e/test_preview.py` passed: authentication, request validation,
  approval and stale identity checks, rejection, concurrent retries, stored
  diff integrity, and `git apply --check` against the pinned fixture.
- Additional checks on the disposable database confirmed that an absent
  matching approval, a changed project baseline, and a different task owner
  deny preview creation or access. The saved preview and its hash survived an
  API restart.
- The example preview was created and inspected interactively in the browser.
  This was not an automated browser test.

The first preview test found a malformed diff; the template was corrected and
the test passed on rerun. Migration `005` was tested on a fresh isolated
database, not on the existing local or Neon databases. No live OpenAI calls,
fixture code execution, diff application, or publication were performed.

## Bounded runner foundation verification: November 15, 2026

- The runner image built successfully. Its one-shot container was run with
  `--network none`, a read-only root filesystem, no Linux capabilities,
  `no-new-privileges`, non-root UID, PID/memory/CPU limits, and a bounded
  temporary filesystem.
- The runner accepted the exact fixed preview, checked and applied it to a
  temporary clone of the pinned fixture, and ran all three fixture tests
  successfully. It has no host repository mount and cannot accept a modified
  diff or arbitrary command.
- `python tests/e2e/test_runner.py`: 4 validation tests passed, including
  changed diff, changed baseline, and oversized input rejection.
- `dotnet build services/api --no-restore`: passed with zero warnings and
  errors. The PowerShell launcher parsed successfully, and its UTF-8 stdin
  transfer to a container was checked separately.

The authenticated launcher was not exercised end-to-end against an approved
API run in this check. This fixed-fixture demonstration is not a security
boundary for hostile or task-generated code. General execution, review,
publication, and production readiness remain unimplemented.
