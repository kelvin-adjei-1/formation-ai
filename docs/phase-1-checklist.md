# Milestone checklist

## Foundation and local planning demo

- [x] Monorepo structure, fixture, Compose services, and health endpoints.
- [x] Task and run creation with input validation and persistent migrations.
- [x] Deterministic plan, pinned commit, version, and SHA-256 fingerprint.
- [x] Plan review and local approve/reject actions.
- [x] Transactional decision and rejection of stale or duplicate requests.
- [x] Frontend lockfile for reproducible installs.
- [x] Local single-user authentication and task ownership.
- [x] Mock/OpenAI planning adapter with bounded, pinned fixture context.
- [x] Verify a live OpenAI request with a locally configured key.
- [x] Show a fixed fixture-only diff after a matching plan approval.
- [x] Run only the fixed example patch and fixture tests in a restricted,
  disposable local container.
- [ ] Isolated execution for generated changes, review workflows, and
  publication.

The full MVP in the original plan is not complete. See
[verification](verification.md) for actual build and runtime evidence.
