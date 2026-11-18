# API & Service Communication Contracts

The current application exposes planning, approval, and durable execution-job
APIs, with health endpoints and a private planner endpoint. No isolated worker
service is deployed; its remaining contract is described below.

## Service Catalog

| Service | Port | Category | Purpose |
|---|---:|---|---|
| Web | 4200 (container 80) | API Layer / UI | Serves the Angular single-page workspace through Nginx. |
| API | 5080 (container 8080) | API Layer | Authenticates the local user, stores workflow state, and coordinates planning and approvals. |
| Orchestrator | 8000 | Business | Produces a deterministic mock plan or calls the configured OpenAI planner. |
| PostgreSQL | 5434 (container 5432) | Infrastructure | Persists projects, tasks, runs, plans, previews, and approvals. |

The runner is a one-shot local Docker invocation launched by the operator
PowerShell script; it is not a Compose service and is not dispatched by the
API. It accepts only the pinned fixture preview.

## API Endpoints Inventory

All `/api` endpoints except sign-in require the local session cookie unless
otherwise noted. State-changing `/api` requests also require
`X-FormationAI-Request: 1`.

| Service | Method | Path | Request Type | Response Type |
|---|---|---|---|---|
| API | GET | `/health/live` | None | `200` health status |
| API | GET | `/health/ready` | None | `200` ready; `503` if PostgreSQL is unavailable |
| API | POST | `/api/session` | `LoginRequest` JSON | `200` user and session cookie; `401` invalid password; rate-limited |
| API | GET | `/api/session` | Session cookie | `200` current user; `401` unauthenticated |
| API | DELETE | `/api/session` | Session cookie and CSRF header | `204` signed out |
| API | GET | `/api/projects` | Session cookie | `200` array of project summaries |
| API | POST | `/api/tasks` | `CreateTask` JSON, session cookie, CSRF header | `201` task/run identity; `400`, `404`, `409`, or `502` on failure |
| API | GET | `/api/tasks` | Session cookie | `200` owner-scoped task summaries |
| API | GET | `/api/runs/{id}` | Run GUID and session cookie | `200` owner-scoped run summary; `404` otherwise |
| API | GET | `/api/runs/{id}/plan` | Run GUID and session cookie | `200` latest plan and immutable identity; `404` if absent or inaccessible |
| API | POST | `/api/runs/{id}/plan-approval` | `PlanDecisionRequest` JSON, session cookie, CSRF header | `200` decision state; `400`, `404`, or `409` |
| API | GET | `/api/runs/{id}/preview` | Run GUID and session cookie | `200` fixed preview, hashes, and matching execution decision; `404` otherwise |
| API | POST | `/api/runs/{id}/preview` | `PreviewRequest` JSON, session cookie, CSRF header | `200` preview available; `400`, `404`, or `409` |
| API | POST | `/api/runs/{id}/preview-approval` | `PreviewApprovalRequest` JSON, session cookie, CSRF header | `200` exact-artifact decision; `400`, `404`, or `409` |
| Orchestrator | GET | `/health/live` | None | `200` service health |
| Orchestrator | POST | `/internal/plan` | `PlanRequest` JSON and `X-Internal-Token` | `200` `PlanContent`; `401` unauthorized; `422` invalid request; `502` provider failure |

The orchestrator's internal endpoint is not exposed through the browser UI.
The API also implements owner-scoped job creation, status and cancellation,
and authenticated internal worker claim, heartbeat and completion endpoints.

## Management & Observability Endpoints

| Service | Endpoint | Custom Metrics |
|---|---|---|
| API | `GET /health/live` | None |
| API | `GET /health/ready` | None |
| Orchestrator | `GET /health/live` | None |

No metrics export, tracing endpoint, Swagger UI, or OpenAPI document is
configured. Health endpoints are unauthenticated and expose only service
readiness/status.

## DTOs & Contracts

- `LoginRequest` is the API sign-in request record.
- `CreateTask` is the API task-creation request record.
- `PlanDecisionRequest` and `PreviewApprovalRequest` represent separate
  decisions; approval of a plan is not execution approval.
- `PreviewRequest` identifies the approved plan required to create the fixed
  example preview.
- `MockPlan` is the API's plan response contract and persisted plan shape.
  Its record properties are init-only, but its array values are not deeply
  immutable.
- `PlanRequest` and `PlanContent` are Pydantic request/response models for the
  internal planner endpoint; unknown properties are rejected.
- API response objects are anonymous camelCase JSON projections, not shared
  versioned DTO packages. No gateway aggregation model, protobuf schema,
  GraphQL schema, or OpenAPI specification was found. JSON is the wire format.

## Communication Patterns

- Browser to Web and Web to API use synchronous HTTP. The SPA proxies API
  requests in development; the Compose Nginx configuration proxies them in the
  container deployment.
- The API synchronously calls PostgreSQL with Npgsql and the orchestrator with
  HTTP. API planning HTTP requests have a 75-second `HttpClient` timeout.
- The orchestrator calls the configured planner synchronously. OpenAI requests
  use HTTPS and a 60-second timeout; deterministic mock mode makes no external
  call. No automatic retry, circuit breaker, or message broker is configured.
- The operator launcher separately retrieves the approved fixed preview and
  starts a one-shot container with no network, a read-only root filesystem,
  dropped capabilities, non-root UID, PID/memory/CPU limits, and bounded
  temporary storage. This Docker setup is a demonstration boundary, not a
  sufficient isolation boundary for hostile generated code.
- Authentication is a local single-user password and an HttpOnly,
  SameSite-Strict cookie. State-changing API calls require a custom CSRF
  header. This is not multi-user authorization or production identity.
- Local Compose browser/API and API/planner traffic use HTTP. OpenAI traffic
  uses HTTPS. The API cookie is marked secure only when the incoming request
  is HTTPS. No deployment-wide TLS policy is defined.
- Compose uses service DNS names for API-to-database and API-to-orchestrator
  calls. The API applies migrations at startup under a PostgreSQL advisory
  lock. The web service depends on the API; the API waits for PostgreSQL
  health. The API applies migrations and application writes with the same
  database role.

## Service Technology Matrix

| Service | Web | Data Access | Discovery | Gateway | Health | Cache | Metrics |
|---|---|---|---|---|---|---|---|
| Web | Angular / Nginx | None | Compose DNS | No | No service endpoint | No | No |
| API | ASP.NET Core Minimal APIs | Npgsql / PostgreSQL | Compose DNS | No | `/health/live`, `/health/ready` | No | No |
| Orchestrator | FastAPI | None | Compose DNS | No | `/health/live` | No | No |
| PostgreSQL | None | PostgreSQL server | Compose DNS | No | `pg_isready` container check | No | No |

## Service Communication Sequence

<!-- mermaid-checked: every participant uses `participant Id as "Label"`, no \n in aliases/messages/notes, every alt/opt/loop closed by end, no `:` inside any alias -->
```mermaid
sequenceDiagram
    participant Browser as "Browser"
    participant Web as "Angular Web"
    participant API as "API"
    participant DB as "PostgreSQL"
    participant Planner as "Orchestrator"
    participant OpenAI as "OpenAI"

    Browser->>Web: Load workspace
    Web-->>Browser: SPA assets
    Browser->>API: POST /api/session
    API-->>Browser: 200 and session cookie
    Browser->>API: POST /api/tasks with CSRF header
    API->>DB: Read project baseline
    DB-->>API: Base commit
    API->>Planner: POST /internal/plan with internal token
    alt Deterministic mock mode
        Planner-->>API: PlanContent
    else OpenAI mode
        Planner->>OpenAI: HTTPS plan request with task and pinned fixture context
        OpenAI-->>Planner: Structured plan response
        Planner-->>API: PlanContent
    end
    API->>DB: Insert task, run, and immutable plan in one transaction
    DB-->>API: Commit
    API-->>Browser: 201 task and run identity
    Browser->>API: GET /api/runs/id/plan
    API->>DB: Read owner-scoped latest plan
    DB-->>API: Plan and immutable identity
    API-->>Browser: Plan review data
    Browser->>API: POST /api/runs/id/plan-approval
    API->>DB: Validate plan identity and store plan decision
    DB-->>API: Commit
    API-->>Browser: Plan decision
    Browser->>API: POST /api/runs/id/preview
    API->>DB: Validate plan approval and store fixed preview
    DB-->>API: Commit
    API-->>Browser: Preview available
    Browser->>API: POST /api/runs/id/preview-approval
    API->>DB: Validate preview identity and store execution decision
    DB-->>API: Commit
    API-->>Browser: Exact-preview decision
    Note over Browser,API: The operator launcher is separate; the API does not dispatch the current runner.
```

## Phase 2 Execution Job Contract

> The durable job routes and lifecycle are implemented; the isolated worker
> boundary remains a design. Generated-code execution remains disabled, and
> the fixed-preview operator launcher remains separate.

### Trust boundaries and immutable job identity

- Treat browser input, task descriptions, planner output, diffs, source code,
  test output, and worker output as untrusted. A proposed path, command, or
  model approval is never an execution permission.
- Only the control-plane API reads/writes job and approval records. Job
  creation must re-check the authenticated owner, project/run relationship,
  current base commit, current immutable artifact hash, plan identity, and
  explicit execution approval. The worker must repeat artifact-hash and
  base-commit verification when it claims the job.
- The API verifies the actual UTF-8 patch against its hash and the 64 KiB limit
  when reading or approving a preview, creating a job, and claiming it. It
  rejects mismatches rather than sending an altered patch to a worker.
- A job is bound to an immutable tuple: job ID, owner, project, run, artifact
  hash, base commit, plan version/hash, execution-approval identity, operation
  enum, and policy version. The worker receives this envelope and the exact
  artifact, not user-selected paths or commands.
- Run untrusted code only inside a dedicated ephemeral VM or equivalently
  strong boundary. Docker alone is not the hostile-code security boundary.
  Keep the worker supervisor outside the sandbox; the sandbox receives no
  database, planner, user-session, Docker-socket, cloud, or worker-control
  credentials.
- The sandbox has no outbound network by default and cannot reach the control
  plane. The supervisor communicates with the control plane over a private,
  authenticated channel; use a distinct worker identity and per-job
  short-lived lease capability, never the planner's shared token.
- The worker must not mount the host repository or unrelated host files. It
  creates a disposable workspace from the pinned base commit, verifies the
  artifact hash, and removes the workspace after every terminal outcome.

### Typed operation and resource policy

Version 1 permits only the server-defined operation
`apply_approved_patch_and_run_fixture_tests`. The server chooses the exact
argument vector `python -m unittest discover -s tests -v`; shell evaluation
and model/user-supplied commands are prohibited. The initial fixture policy
allows only `app.py` and `tests/test_app.py`, the pinned fixture repository,
and a patch input no larger than 64 KiB.

Use the existing demonstration limits as initial ceilings to validate in the
actual worker environment: one CPU, 256 MiB memory, 64 processes, a 64 MiB
temporary filesystem, no network, and a 45-second test-command timeout.
Enforce an overall wall-clock deadline and actively bound captured output;
persist at most 12 KiB of combined stdout/stderr summary. The fixed-preview
runner now actively bounds captured output, but the future worker must
independently enforce and validate this limit. Any policy expansion requires a
new policy version and tests.

### Client and worker operations

| Operation | Proposed contract |
|---|---|
| `POST /api/runs/{runId}/jobs` | Owner-authenticated; requires an idempotency key and the exact approved artifact identity. Accepts only the operation enum; returns `202` with the job ID and `queued` state. Same key and same request returns the original job; same key with a different request returns `409`. |
| `GET /api/jobs/{jobId}` | Owner-authorized status and bounded result summary; return `404` for another owner's job. |
| `POST /api/jobs/{jobId}/cancel` | Owner-authorized and idempotent. A queued job becomes cancelled immediately. A running job records a cancellation request; report `cancelled` only after the supervisor stops the sandbox and confirms workspace cleanup. |
| `POST /internal/jobs/claim` | Supervisor-only atomic claim. The API returns one immutable job envelope and a short-lived lease capability; no worker database access. |
| `POST /internal/jobs/{jobId}/heartbeat` | Supervisor-only lease renewal, bounded by the job deadline and verified against the current lease. |
| `POST /internal/jobs/{jobId}/complete` | Supervisor-only terminal result submission after cleanup. Validates lease, exit status, output bounds, and legal transition; duplicate identical completion is idempotent, conflicting completion is rejected. |

### Lifecycle, leases, retries, and audit

The state machine is `queued -> running -> succeeded | failed | cancelled`,
with `queued -> cancelled` also allowed. A queued job may transition directly
to `failed` only when claim-time preflight rejects a stale approval or artifact,
or its deadline has expired; no worker execution starts in that case. A running
job carries a lease owner, lease expiry, and heartbeat timestamps; claim is an
atomic transition, not a separate durable state. Only the API may change state.
Terminal states are immutable.

The API sweeps expired leases every five seconds so abandoned jobs fail without
requiring another job request; database failures are logged and retried after
five minutes. Job status reads are read-only and do not trigger lease recovery.

Use atomic claims with a short lease and periodic heartbeat, while enforcing a
separate hard wall-clock job deadline. Cancellation of a running job is a
request, not a terminal transition, until process termination and workspace
teardown are confirmed. If a lease expires or a worker disappears, fail closed
as `failed`; do not automatically requeue work that may still be running.
Automatic retries are disabled in version 1. Retrying requires a new immutable
artifact and fresh explicit approval.

Record append-only events for request, claim, heartbeat/lease extension,
cancellation request, terminal result, and cleanup. Each event binds the actor
or worker identity, job ID, prior/new state, artifact and base identity, policy
version, timestamp, and result summary/hash. The database copies the immutable
artifact hash, base commit, and policy version onto every event; terminal
completion events also contain a hash of the bounded output summary. Never store
credentials or treat logs as trusted instructions. Retain only bounded output
summaries; terminal workspaces are always removed.

Confirmed retention policy: retain result summaries for 30 days after a job
becomes terminal and audit metadata for 365 days after each event. Active jobs
are not removed by retention cleanup. After terminal retention expires, remove
the job record and its remaining events together.

### Release-gate tests

Before enabling any generated-code execution, validate duplicate idempotency
keys, concurrent claims, restart and lease recovery, stale or rejected
approval, changed artifact/base, cross-owner access, cancellation races,
lease expiry, unapproved paths/operations, path traversal, oversized input and
output, timeouts, resource exhaustion, network denial, credential denial, and
workspace cleanup after every exit path. Run against disposable database and
worker infrastructure; do not use the existing Neon database as a test target.
