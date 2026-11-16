# Phase 2 checklist: secure execution foundation

## Goal and non-goals

Build the durable, approval-bound job lifecycle and isolated worker needed
before the product can safely execute generated changes. Start with design and
threat modeling; do not broaden the fixed-preview runner into a general code
runner as an intermediate shortcut.

Phase 2 does not include automatic pull-request publication or treating model
output, a plan approval, or a proposed command/path as execution permission.
Generated-code execution stays disabled until every security gate below passes.

## Progress

The first approval-bound execution gate is implemented for the fixed preview:
it is separate from plan approval and enforced by the API, UI, and operator
launcher. Durable jobs, generated-code execution, and the dedicated worker
boundary remain unimplemented.

## Define trust boundaries and policy

- [ ] Document assets, trust boundaries, attacker-controlled inputs, and
  worker-to-control-plane communication.
- [x] Separate plan approval from authorization to execute a specific immutable
  change artifact; require a fresh, explicit approval bound to the artifact,
  base commit, project, and approving actor.
- [ ] Define typed job operations, allowed project and repository scope,
  permitted paths, test commands, output limits, timeouts, and resource quotas.
- [ ] Default to no outbound network and no inherited credentials; document
  any future exception as an explicit policy change.
- [ ] Define retention, cleanup, cancellation, retry, and audit requirements
  before implementation.

## Durable job lifecycle

- [ ] Add a versioned database migration for jobs, immutable artifact identity,
  lifecycle timestamps, bounded result metadata, and audit events.
- [ ] Define and enforce legal state transitions for queued, claimed/running,
  succeeded, failed, and cancelled jobs.
- [ ] Make job creation idempotent and bind it to the authorized owner,
  project, artifact hash, and base commit.
- [ ] Implement atomic worker claims with leases so restarts and competing
  workers cannot execute the same job concurrently.
- [ ] Add bounded, owner-authorized job status and result retrieval.
- [ ] Persist exit status and bounded stdout/stderr summaries without storing
  credentials or treating logs as trusted instructions.
- [ ] Support cancellation, lease expiry, cleanup, and a documented retry
  policy; do not report success for interrupted or incomplete work.

## Isolated worker boundary

- [ ] Implement a dedicated disposable worker boundary appropriate for
  untrusted code; do not rely on Docker alone as the security boundary.
- [ ] Keep the worker outside the API container and deny access to the Docker
  socket, host repository, database credentials, planner credentials, and
  unrelated host files.
- [ ] Use an ephemeral workspace pinned to the approved base commit and
  verify the artifact hash before applying any change.
- [ ] Enforce typed allowlisted operations and path containment independently
  of model-generated plans, diffs, and commands.
- [ ] Enforce non-root execution, read-only base filesystem, least privilege,
  process/time/memory/disk limits, bounded logs, and default-deny network.
- [ ] Guarantee workspace teardown after success, failure, timeout, or
  cancellation.

## Control plane and operator workflow

- [ ] Add authenticated APIs to request a job, cancel it, and retrieve status
  and results; authorize every operation against the owning user and project.
- [ ] Re-check approval and immutable artifact identity when accepting a job
  and when the worker claims it.
- [ ] Keep job dispatch asynchronous so API requests do not block on builds or
  tests; surface pending, running, and terminal states clearly.
- [ ] Record who approved, requested, claimed, cancelled, and completed each
  job, with timestamps and artifact identity.
- [ ] Keep the current fixed-preview demonstration isolated from the new
  generated-change workflow until the security gates pass.

## Validation and release gate

- [ ] Test persistence and state recovery across API and worker restarts.
- [ ] Test duplicate submissions, concurrent claims, stale approval, changed
  artifact/base commit, cross-owner access, cancellation races, and lease
  expiry.
- [ ] Test policy rejection for unapproved paths/commands, path traversal,
  oversized artifacts/output, timeouts, and resource-limit exhaustion.
- [ ] Verify worker isolation and network/credential denial in the actual
  deployment environment.
- [ ] Run focused integration tests on a disposable database and worker; do
  not use the existing Neon database as a test target.
- [ ] Document unresolved risks and obtain an explicit security review before
  enabling generated-code execution for users.

Phase 2 is complete only when the lifecycle, worker boundary, enforcement, and
validation gates above are implemented and demonstrated. Pull-request
publication and broader review/QA automation should be planned as a later
phase, after execution results and approvals are reliably bound to immutable
artifacts.
