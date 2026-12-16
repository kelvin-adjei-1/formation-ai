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
launcher. The versioned job schema and initial control-plane lifecycle are
implemented and covered by isolated PostgreSQL integration tests for API
restart persistence, concurrent completion replay, cancellation races, lease
expiry, and retention cleanup. A periodic lease sweep now expires abandoned
jobs independently of status reads, which remain read-only. The experimental
worker now reaps private staging after a process restart and terminates QEMU
when its supervisor is killed. A forced stop/restart of the Google Cloud
development VM verified persistent-workspace recovery using a synthetic
crash fixture, and a separate real-QEMU test verified recovery after its
supervisor was killed. Physical host failure and deployed worker/API recovery
remain outstanding; generated-code execution remains disabled. The target
boundary is Linux/KVM with QEMU/KVM. A trusted minimal
guest has booted with KVM and no network device on the Google Cloud development
host. An experimental single-job worker now claims and validates only the
exact fixed fixture, supervises a trusted KVM guest, and reports a bounded
result after staged-image cleanup. It has passed a mock-API integration on
the KVM host, not a real API or deployment isolation test. Deployment
validation and a secure boundary for untrusted code remain outstanding. See the
[API and execution-job contract](../.github/modernize/assessment/engines/facts/api-service-contracts.md)
and the [Phase 3 preparation checklist](phase-3-checklist.md).

The fixed-preview runner now drains command output with a bounded in-memory
tail and a 12 KiB UTF-8 summary. The experimental worker publishes only fixed
result summaries, not guest serial output, and QEMU receives a minimal
environment. Regression tests confirm secret-shaped and instruction-shaped
guest output is not published or acted on. This evidence applies only to the
fixed-fixture worker, not future arbitrary-code execution.

The experimental worker handles SIGINT and SIGTERM by stopping QEMU, cleaning
staged images, and leaving the job for lease expiry rather than reporting
completion. QEMU uses a parent-death launcher. Staging is kept under a
private per-user root protected by an exclusive lock; the next worker start
removes only stale, owner-controlled workspaces. Process-level SIGKILL and
restart tests cover QEMU termination and workspace reaping. The real-QEMU
crash test killed its worker supervisor and verified that QEMU exited and
staging was reaped on restart. A separate forced VM stop/restart verified that
a synthetic locked workspace survived on the persistent boot disk and was
removed by the actual workspace recovery code. These tests do not simulate
physical host failure or exercise the deployed fixture worker/API job.
Tests also verify staged-image teardown before reporting success, failure,
timeout, or confirmed cancellation.

The API also verifies the stored patch bytes and 64 KiB limit before preview
retrieval, approval, job creation, and claim. Tampered or oversized queued
artifacts fail closed without issuing a worker lease.

The selected worker direction is a pinned minimal Debian-based guest and a
workstation-initiated IAP SSH reverse tunnel to the loopback control plane.
Neither is deployed yet. The pinned AMD64 Debian-based fixed-fixture guest
runs only an embedded, exact transformation and its fixed tests; it does not
apply arbitrary patches. An image staging helper verifies operator SHA-256 pins
and creates temporary copies. Trusted kernel/image provenance, same-account
isolation, physical-host and deployed-worker recovery remain outstanding.
The worker now supports persistent polling and has a systemd service template
with loopback IP filtering and cgroup resource limits. Neither the unit nor
real-API/tunnel integration has been validated on a deployed host. This
template runs only the fixed fixture and is not a boundary for untrusted code.

The updated transient host probe passed on the Linux/KVM development host,
including the 512 MiB per-file limit. A separate read-only installed-service
check has mocked regression tests but has not been validated on that host;
systemd settings alone would not prove isolation. See
[verification](verification.md) for the probe's scope.

## Define trust boundaries and policy

- [x] Document assets, trust boundaries, attacker-controlled inputs, and
  worker-to-control-plane communication.
- [x] Separate plan approval from authorization to execute a specific immutable
  change artifact; require a fresh, explicit approval bound to the artifact,
  base commit, project, and approving actor.
- [x] Define typed job operations, allowed project and repository scope,
  permitted paths, test commands, output limits, timeouts, and resource quotas.
- [x] Default to no outbound network and no inherited credentials; document
  any future exception as an explicit policy change.
- [x] Confirm retention periods for result summaries and audit metadata before
  implementation.
- [x] Define cleanup, cancellation, retry, and audit-event requirements before
  implementation.

## Durable job lifecycle

- [x] Add a versioned database migration for jobs, immutable artifact identity,
  lifecycle timestamps, bounded result metadata, and audit events.
- [x] Define legal state transitions for queued, running, succeeded, failed,
  and cancelled jobs, including fail-closed claim-time preflight rejection.
- [x] Enforce those state transitions in the API and database.
- [x] Make job creation idempotent and bind it to the authorized owner,
  project, artifact hash, and base commit.
- [x] Implement atomic worker claims with leases so restarts and competing
  workers cannot execute the same job concurrently.
- [x] Add bounded, owner-authorized job status and result retrieval.
- [x] Persist exit status and enforce bounds on stdout/stderr summaries.
- [x] Verify credential-safe output handling for the fixed-fixture worker; do
  not treat logs as trusted instructions.
- [x] Support queued cancellation, running cancellation requests, and
  worker-confirmed cancellation.
- [x] Periodically fail jobs with expired leases; do not automatically requeue
  work that may still be running.
- [x] Document that automatic retries are disabled and require fresh approval.
- [ ] Verify workspace cleanup after every exit path; do not report success for
  interrupted or incomplete work (SIGKILL/restart and forced VM
  stop/restart are tested with a synthetic crash fixture; deployed worker,
  real-QEMU, and physical-host recovery remain open).

## Isolated worker boundary

- [ ] Implement a dedicated disposable worker boundary appropriate for
  untrusted code; do not rely on Docker alone as the security boundary.
- [ ] Validate the fixed-fixture systemd service template on the target
  Debian 12 or Ubuntu 24.04 KVM host, including cgroup-v2 IP filtering, KVM
  device permissions, resource limits, restart behavior, and the IAP reverse
  tunnel. The transient cgroup, IP, KVM, and file-size probe passed on the
  development host; the installed service, restart behavior, and IAP tunnel
  remain unverified. This is deployment plumbing only and does not satisfy
  the untrusted-code boundary.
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

- [x] Add authenticated APIs to request a job, cancel it, and retrieve status
  and results; authorize every operation against the owning user and project.
- [x] Re-check approval and immutable artifact identity when accepting a job
  and when the worker claims it.
- [x] Keep job dispatch asynchronous so API requests do not block on builds or
  tests; surface pending, running, and terminal states clearly.
- [x] Record who approved, requested, claimed, cancelled, and completed each
  job, with timestamps and artifact identity.
- [x] Keep the current fixed-preview demonstration isolated from the new
  generated-change workflow until the security gates pass.

## Validation and release gate

- [x] Test job persistence across an API restart.
- [x] Test worker restart/recovery and workspace teardown (SIGKILL/restart,
  real-QEMU parent-death cleanup, forced VM stop/restart workspace recovery,
  and lease-expiry/no-requeue behavior).
- [x] Test duplicate submissions, concurrent claims, cancellation races, and
  lease expiry on a disposable database.
- [x] Test that malformed artifact identity and changed artifact/base commit
  are rejected before creating a job.
- [x] Test stale approval and cross-owner access using simulated foreign-owned
  records; actual multi-user authentication is not implemented.
- [x] Test rejection of unsupported operations and oversized worker output.
- [ ] Test worker path/command policy, path traversal, oversized artifacts,
  timeouts, and resource-limit exhaustion. Fixed-fixture tests cover rejection
  of altered traversal/command patches and oversized input, deadline cleanup,
  and a staging file-size-limit failure. The general path/command policy and
  isolated worker for generated code are not implemented; deployed CPU,
  memory, process, and disk exhaustion cannot yet be tested.
- [ ] Verify worker isolation and network/credential denial in the actual
  deployment environment.
- [x] Run focused control-plane integration tests on a disposable database; do
  not use the existing Neon database as a test target.
- [ ] Run integration tests against the isolated worker; do not use the
  existing Neon database as a test target.
- [ ] Document unresolved risks and obtain an explicit security review before
  enabling generated-code execution for users.

Phase 2 is complete only when the lifecycle, worker boundary, enforcement, and
validation gates above are implemented and demonstrated. Pull-request
publication and broader review/QA automation should be planned as a later
phase, after execution results and approvals are reliably bound to immutable
artifacts.
