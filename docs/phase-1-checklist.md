# Phase 1 checklist: local planning and fixed preview runner

## Completed

- [x] Monorepo structure, fixture, Compose services, and health endpoints.
- [x] Task and run creation with input validation and persistent migrations.
- [x] Deterministic plan, pinned commit, version, and SHA-256 fingerprint.
- [x] Plan review and local approve/reject actions.
- [x] Transactional decisions with stale and duplicate request rejection.
- [x] Frontend lockfile for reproducible installs.
- [x] Local single-user authentication and task ownership.
- [x] Mock/OpenAI planning adapter with bounded, pinned fixture context.
- [x] Verify a live OpenAI request with a locally configured key.
- [x] Show a fixed fixture-only diff after a matching plan approval.
- [x] Run only the fixed example patch and fixture tests in a restricted,
  disposable local container.
- [x] Verify the authenticated approval-to-runner flow against an isolated
  Compose stack.

Phase 1 is complete as a local planning and fixed-fixture demonstration. It
does not deliver generated-code execution, durable execution jobs, review
workflows, or publication. Those capabilities require the security and
reliability foundation tracked in [Phase 2](phase-2-checklist.md); the fixed
preview runner is not a boundary for hostile or task-generated code.

See [verification](verification.md) for the evidence and limitations.
