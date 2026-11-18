# Architecture and trust boundaries

Angular -> ASP.NET Core -> PostgreSQL. The API is the only database writer and
calls the FastAPI planner over the Compose network with an internal shared token.
The planner uses either a deterministic mock or OpenAI; it never runs or edits
the fixture. OpenAI mode sends the submitted task and three allowlisted files
from the pinned, bundled fixture to the provider.

The API uses a local single-user password and an HttpOnly, SameSite=Strict cookie.
State-changing requests require a custom header, and sign-in is rate limited.
New tasks belong to the fixed local identity. Existing anonymous tasks retain a
null owner and are inaccessible through the API. Decisions record the local
identity, version, and SHA-256 hash in one transaction, locking the run to
reject stale and duplicate decisions.

An approved run can create one persistent, deterministic example diff. The API
checks the current project and run baseline, latest plan version and hash, and
matching recorded approval under database locks. The fixed template is pinned
to the bundled fixture commit; retries return the existing preview. The diff
and its SHA-256 are stored along with the approved plan identity. This is a
demonstration, not a change derived from the task or an approval to apply it.
The preview service neither reads nor writes the working tree, invokes a
provider, or executes code. A separate local-only launcher can fetch this
saved preview and run only its exact pinned fixture patch in a one-shot,
restricted Docker container; the API cannot start that worker. Running even
this fixed preview requires a second, explicit approval bound to the diff hash,
project, base commit, plan version, and local actor. Plan approval alone is
never execution authorization.

The fixture is read from the bundled Git object database, not the working tree;
the planner checks the commit against the configured fixture commit. Requests,
provider output and fixture context are bounded. The provider response is
validated before a plan is saved; errors do not fall back to a mock plan.

## Important limitations

- Local, single-user prototype only. The password is configured locally and is
  not a managed identity, multi-user access control system, or production-ready
  account management. Cookies use HTTP on localhost. Do not expose the app.
- The API does not apply diffs, write repositories, execute tests, or publish.
  The local runner is limited to the exact fixed fixture preview and tests; no
  task-generated code is accepted. It requires the separately recorded
  preview approval and does not write to the host repository.
- A durable execution-job control plane records jobs bound to approved
  artifacts, enforces idempotency and leased state transitions, and retains
  bounded results and append-only audit events. It does not execute jobs:
  there is no isolated generated-code worker, and task-generated execution
  remains disabled.
- The API performs migrations and application writes with the same database role.
  Split credentials and use least privilege before shared deployment.
- Plan generation is synchronous. Provider failures return an error rather than
  saving a task; there is no durable asynchronous job or automatic retry.
- The model is not a security boundary: proposed paths and tests cannot be used
  as execution permissions without independent policy checks.

Before generalizing execution beyond the fixed fixture demonstration, implement
and validate a dedicated isolated worker, strict path and command policies,
stronger resource/network limits, workspace teardown, and security testing.
The existing job control plane and worker boundary contract are described in
the [Phase 2 API and execution-job contract](../.github/modernize/assessment/engines/facts/api-service-contracts.md);
the isolated worker is not implemented. Before publication, bind approval to
the final artifact and target and enforce idempotency with narrowly scoped
credentials. Docker alone is not a sufficient boundary for hostile code.
