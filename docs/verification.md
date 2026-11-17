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

## Authenticated preview-runner integration verification: November 16, 2026

- Built and started the current application in a separate Compose project with
  its own disposable local PostgreSQL volume and the deterministic mock
  provider. The existing local stack and Neon database were not changed.
- `tests/e2e/test_runner_integration.py` passed end to end: sign-in, task and
  mock plan creation, exact-plan approval, preview creation and retrieval, then
  invocation of the PowerShell launcher and restricted Docker runner.
- The worker applied the approved fixed preview to a temporary clone of the
  pinned fixture and all three fixture tests passed.
- `python tests/e2e/test_runner.py`: 5 validation tests passed, including
  changed patch, missing final newline, changed baseline, and oversized input
  rejection.

Integration caught a byte-for-byte mismatch between the API preview's final
newline and the runner allowlist; the runner now checks the exact API output.
The workflow still executes only this fixed demonstration patch. Arbitrary
generated code, durable execution records, review, and publication remain
unimplemented.

## Phase 2 approval-gate verification: November 16, 2026

- Migration `006_execution_approval.sql` applied successfully to a fresh,
  isolated PostgreSQL volume. The existing local and Neon databases were not
  changed.
- API and Angular builds passed. `tests/e2e/test_preview.py` passed with
  approval concurrency, duplicate-decision, rejection, and hash/baseline
  mismatch checks.
- `tests/e2e/test_runner_integration.py` passed on an isolated mock stack:
  plan approval alone was rejected by the launcher before it built or started
  the worker; approving the exact preview then allowed only the fixed fixture
  patch and its three tests to run.
- `python tests/e2e/test_runner.py`: 5 validation tests passed.

This adds an explicit artifact approval, not a durable job queue or a
general-purpose worker. Task-generated code remains disabled; the existing
local-password identity and Docker-based fixture runner remain demonstration
only.

## Phase 2 approval UI browser verification: November 16, 2026

- Started a separate Compose project on the test ports with its own disposable
  PostgreSQL volume and checked the authenticated UI at `127.0.0.1:14200`.
- In the browser, created two plans, approved each plan, and created the fixed
  fixture preview. Approving the first exact preview showed the approved
  confirmation; rejecting the second showed the rejected state. No preview was
  executed.
- The configured OpenAI planner was used for both plans. Only generic task
  descriptions about the public fixture were submitted; no credentials or
  private repository content were included.
- This was an interactive Playwright browser check, not a committed automated
  browser test suite. The isolated test containers and database volume were
  removed afterward; the existing local stack and Neon database were not
  changed.

## Phase 2 durable control-plane verification: November 17, 2026

- `dotnet build services/api/FormationAI.Api.csproj --no-restore`: passed with
  zero warnings and errors.
- `tests/e2e/test_jobs.py` passed against a fresh disposable local PostgreSQL
  cluster and a local deterministic planner mock. Coverage includes
  idempotency, malformed and changed artifact identity, unsupported operations,
  concurrent claims and completion replay, output limits, cancellation races,
  and autonomous lease expiry through read-only status polling.
- `git diff --check` and Python syntax validation passed. The test services and
  disposable database were stopped and removed; the existing Neon database was
  not used.

This validates the durable control plane, not an isolated worker. A Linux/KVM
host was unavailable for this check, so workspace teardown, worker restart,
credential/network isolation, and generated-code execution remain unverified
and disabled.
