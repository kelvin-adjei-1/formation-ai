# Phase 3 preparation: QA/reviewer workflows and pull-request publication

Phase 3 is prepared but not started. It depends on Phase 2 being completed and
security-reviewed. Until then, the application must not execute task-generated
code or publish task-generated changes.

## Entry gates

- [ ] Complete the Linux/KVM QEMU worker and every Phase 2 isolation, teardown,
  recovery, credential/network, and policy test.
- [ ] Obtain explicit security review and record the Phase 2 release decision.
- [ ] Define authenticated repository ownership and authorization. The current
  local single-user identity is not sufficient for shared or multi-user
  publication.

## Goals

- Run allowlisted QA checks for one immutable, approved artifact inside the
  Phase 2 worker boundary; record bounded, attributable test evidence.
- Provide read-only review of the exact diff, base commit, policy, and QA
  evidence. Reviewers cannot change the artifact or authorize execution.
- After a separate human publication approval, create an auditable pull request
  for that exact reviewed artifact. Never merge automatically.

## Work items

- [ ] Choose the GitHub integration model and repository permission scope.
- [ ] Define the review contract: evidence, severity levels, blocking findings,
  reviewer independence, and behavior when tests or review are inconclusive.
- [ ] Design review and QA jobs that consume immutable artifact identities and
  execute only inside the Phase 2 worker policy.
- [ ] Add a human approval gate bound to the reviewed artifact, base commit,
  target repository, and publication action.
- [ ] Implement least-privilege, short-lived publication credentials; keep them
  outside the worker and never expose them to generated code or reviewer input.
- [ ] Publish to a new branch with stable idempotency and audit records. Reject
  a changed base or artifact; never force-push or merge automatically.
- [ ] Add UI states for QA, review findings, publication approval, PR creation,
  retries, and provider/API failures.
- [ ] Validate duplicate requests, stale approvals, changed bases, repository
  authorization, permission denial, provider outages, rate limits, and
  publication reconciliation.

## Decisions required before implementation

- GitHub App versus another narrowly scoped integration.
- Whether a PR may be created with non-blocking findings and what counts as a
  blocking finding.
- Branch naming, target-branch selection, and conflict handling.
- Whether Phase 3 initially supports only the existing fixture or user-owned
  repositories after identity and authorization are implemented.

Phase 3 exits only when each PR is traceable to a reviewed immutable artifact,
the required human approval, and reproducible QA evidence. A successful PR
creation is not a merge approval.
