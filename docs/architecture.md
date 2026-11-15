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

The fixture is read from the bundled Git object database, not the working tree;
the planner checks the commit against the configured fixture commit. Requests,
provider output and fixture context are bounded. The provider response is
validated before a plan is saved; errors do not fall back to a mock plan.

## Important limitations

- Local, single-user prototype only. The password is configured locally and is
  not a managed identity, multi-user access control system, or production-ready
  account management. Cookies use HTTP on localhost. Do not expose the app.
- No execution, repository writes, test execution, or publication exist.
- The API performs migrations and application writes with the same database role.
  Split credentials and use least privilege before shared deployment.
- Plan generation is synchronous. Provider failures return an error rather than
  saving a task; there is no durable asynchronous job or automatic retry.
- The model is not a security boundary: proposed paths and tests cannot be used
  as execution permissions without independent policy checks.

Before executing code, implement a dedicated isolated worker, authoritative
approval enforcement, strict path and command policies, resource/network limits,
durable jobs, cancellation, and security testing. Before publication, bind
approval to the final artifact and target and enforce idempotency with narrowly
scoped credentials. Docker alone is not a sufficient boundary for hostile code.
