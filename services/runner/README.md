# Bounded preview runner (Phase 3 foundation)

The local operator can run `scripts/run-approved-preview.ps1 -RunId <run-id>`
after signing in credentials are available as `LOCAL_LOGIN_PASSWORD`. The script
fetches the saved preview from the loopback API, which only creates previews
after a matching plan approval. It also requires a separate approval of the
exact preview artifact before starting a disposable Docker container.

This is deliberately not a general code runner. It accepts only the exact
fixed preview patch and pinned fixture commit; task-generated code, arbitrary
commands, API-triggered execution, repository writes, and publication are not
supported. The container has no network, credentials, Docker socket, or host
repository mount. It runs non-root with a read-only root filesystem, dropped
capabilities, no-new-privileges, a PID/memory/CPU limit, and a bounded writable
temporary filesystem. It applies the patch to a temporary fixture clone and
runs only `python -m unittest discover -s tests -v`. Captured command output is
drained continuously and retains at most 12 KiB as a UTF-8 summary.

The preview source, patch, and commit are duplicated here intentionally as a
strict allowlist; changed previews are rejected rather than executed. Keep the
patch byte-for-byte synchronized with `ChangePreview` and run the runner tests
when updating it.

`fixture_policy.py` also provides artifact preflight for a future job worker:
it checks the operation and policy version, pinned base commit, bounded UTF-8
patch and SHA-256, then accepts only this exact fixed patch. This is not claim
authentication, lease validation, path-policy support for arbitrary patches,
or a worker; no job dispatch uses it yet.

Run `python tests/e2e/test_runner_integration.py` with the local mock stack,
Docker Desktop, and `LOCAL_LOGIN_PASSWORD` set to exercise sign-in through
approval, preview retrieval, and the launcher as one flow.

Docker is not considered a sufficient boundary for hostile or arbitrary
generated code. Do not remove these restrictions or generalize the accepted
patch. The output handling does not establish descendant process cleanup or
credential-safe logging for an untrusted worker. Before expanding beyond this
fixed demonstration, use a dedicated
disposable worker/VM, authoritative approval enforcement, typed allowlisted
operations, strict path and command policies, stronger resource/network
controls, durable jobs, cancellation, and security testing.
