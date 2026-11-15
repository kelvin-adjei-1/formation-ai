# Architecture and trust boundaries

## Current planning milestone

Angular -> ASP.NET Core -> PostgreSQL. The API is the only database writer.
Creating a task atomically inserts its run and one deterministic mock plan.
The plan is serialized as UTF-8 JSON, and its SHA-256 digest and version are
stored with it. `contentJson` on the plan endpoint is the exact hashed text.

An approval request includes that version and hash. The API locks the run,
checks its status and latest plan, then records the decision and status in one
transaction. Duplicate, stale, and conflicting decisions return 409. This is
concurrency control for a prototype, **not an authorization boundary**.
The actor is labeled `local-demo`; it is not a verified user identity.

The FastAPI orchestrator only provides a health endpoint. It does not create
plans or call OpenAI. There is no runner or publication service. Existing
Phase 1 tasks are retained but have no plan; create a new task for this demo.

## API

- `GET /api/projects`: the allowlisted fixture.
- `POST /api/tasks`: create a task, run, and mock plan atomically.
- `GET /api/tasks`, `GET /api/runs/{id}`: saved tasks and run state.
- `GET /api/runs/{id}/plan`: latest plan, version, base commit, and digest.
- `POST /api/runs/{id}/plan-approval`: local demo decision against that version
  and digest. `approved` must explicitly be true or false.

Migrations are versioned and applied transactionally under an advisory lock
on API startup. The database volume persists across normal Compose restarts.
The optional `infra/compose.neon.yaml` override connects the API to a hosted
PostgreSQL database using the locally supplied `.env.neon` value; it does not
copy data from the Docker volume. Use a direct endpoint because the API runs
migrations at startup. The same credential currently owns migrations and
application writes; this is appropriate only for the local prototype.

## Explicit limitations

- Local, unauthenticated, single-user demonstration only; never expose it to
  public networks or use sensitive tasks. All published ports bind to loopback.
- Mock criteria are generic and paths/tests are placeholders; there is no
  repository analysis, LLM provider, budget enforcement, or agent orchestration.
- No writes to the fixture, generated-code execution, GitHub integration, or
  publication exist. Multiple submitted tasks are currently permitted because
  no execution takes place.
- The database owner runs migrations and the API; use a separate restricted
  application role and migration role before any shared deployment.

Before executing code, implement authenticated users and internal services,
authorization for every request, plan validation and immutable versioning,
durable events and leases, a dedicated isolated worker, strict path and command
policies, resource/network limits, cancellation, and security testing. Before
publication, bind approval to the final artifact and target and enforce
idempotency with narrowly scoped credentials. Docker alone is not a sufficient
boundary for hostile workloads.
