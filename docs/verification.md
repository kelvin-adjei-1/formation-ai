# Verification record

## Earlier planning demo

Checked November 15, 2026 on Windows with Docker Desktop, Node 22.12.0,
.NET SDK 10.0.302, and Python.

## Passed

- `dotnet build services/api --no-restore`: zero warnings and errors.
- `npm run build` in `apps/web`: Angular production build succeeded.
- `docker compose --env-file .env -f infra/compose.yaml config --quiet`.
- `docker compose --env-file .env -f infra/compose.yaml up --build -d`:
  the database, API, orchestrator, and web containers started.
- `python tests/e2e/smoke.py`: task input validation, plan retrieval and
  fingerprint, approval, rejection, stale and duplicate decisions, and
  concurrent decisions.
- `powershell -ExecutionPolicy Bypass -File scripts/check-persistence.ps1`:
  a task, mock plan, and approval survived an API restart.
- Browser check: created the sample task, reviewed its mock plan, approved it,
  and observed the approved status.
- Fixture unit tests: two passed. Contract JSON files parse successfully.

### Limitations at that time

At that time identity and authorization, OpenAI calls, repository analysis or modification,
isolated execution, agent/QA/reviewer workflows, PR publication, and the full
security and acceptance suite in the original plan. The decision feature is
for an unauthenticated local demo and must not be used as an execution gate.

Smoke and persistence checks create sample records in the local database.
The database volume is retained across normal `docker compose down`.

### Hosted PostgreSQL check

On November 15, 2026, the optional Neon Compose override was tested against
a newly created, empty database on an isolated development branch. The API
connected over TLS, applied its migrations, and passed the workflow smoke and
restart-persistence checks. These checks created sample records in that
database. Existing local Docker data was not copied.

## Local authenticated planning

Checked November 15, 2026 against a separate Docker Compose project with its
own PostgreSQL volume and the deterministic mock provider:

- API and Angular builds succeeded.
- Unauthenticated API and internal planner requests were rejected.
- Local sign-in, task creation, decision, stale version/hash/commit, duplicate
  and concurrent decisions passed the smoke suite.
- An anonymous legacy task remained in the test database but was inaccessible
  through the authenticated API.
- A simulated missing OpenAI key produced a 502 and did not save a task.
- Fixture pinning and the OpenAI adapter's success and invalid-output paths were
  tested using stubbed HTTP responses; no external model call was made.
- An authenticated approved plan survived an API restart.
- Browser check: sign in, create and review a mock plan, approve, and sign out.

Live OpenAI generation has not been verified without a configured key and an
authorized external request. The new migrations have not been applied to the
existing Neon development database during this check. Repository execution and
publication remain disabled.

## Phase 2 verification: November 15, 2026

The current source was tested using a separate Compose project and a disposable
local PostgreSQL volume; the existing Neon database was not changed.

- API build and Angular production build: passed.
- Mock-provider API smoke suite: passed, including validation, authentication,
  plan hash, approval, rejection, stale inputs, and concurrent decisions.
- Fixture and stubbed OpenAI adapter tests: 3 passed.
- Three additional API journeys: 3 passed after resetting the local login rate
  limiter. The first attempt hit HTTP 429 because earlier tests had consumed
  the shared login quota; a restart reset the test limiter before retry.
- Browser: signed in, created and approved a mock plan, and observed the
  approved state. This was an interactive browser check, not an automated
  Playwright test suite.
- With user approval, one live OpenAI request generated a structured plan
  with four acceptance criteria for the pinned public fixture. Approval was
  recorded, and the plan and decision survived an API restart.

Remaining gaps: the Phase 2 migrations and live planning flow were not verified
against the existing Neon database in this run. Tests do not establish
production-grade security, multi-user isolation, or readiness for code execution.

## Fixture preview verification: November 15, 2026

The preview was tested on a disposable local Compose stack using the mock
planner; the existing database and application were not modified.

- API and Angular builds passed. Angular assets use content-hashed filenames.
- Existing API smoke suite and three stubbed planner tests passed.
- `tests/e2e/test_preview.py` passed: authentication, request validation,
  approval and stale identity checks, rejection, concurrent retries, stored
  diff integrity, and `git apply --check` against the pinned fixture.
- Additional checks on the disposable database confirmed that an absent
  matching approval, a changed project baseline, and a different task owner
  deny preview creation or access. The saved preview and its hash survived an
  API restart.
- The example preview was created and inspected interactively in the browser.
  This was not an automated browser test.

The first preview test found a malformed diff; the template was corrected and
the test passed on rerun. Migration `005` was tested on a fresh isolated
database, not on the existing local or Neon databases. No live OpenAI calls,
fixture code execution, diff application, or publication were performed.

## Bounded runner foundation verification: November 15, 2026

- The runner image built successfully. Its one-shot container was run with
  `--network none`, a read-only root filesystem, no Linux capabilities,
  `no-new-privileges`, non-root UID, PID/memory/CPU limits, and a bounded
  temporary filesystem.
- The runner accepted the exact fixed preview, checked and applied it to a
  temporary clone of the pinned fixture, and ran all three fixture tests
  successfully. It has no host repository mount and cannot accept a modified
  diff or arbitrary command.
- `python tests/e2e/test_runner.py`: 4 validation tests passed, including
  changed diff, changed baseline, and oversized input rejection.
- `dotnet build services/api --no-restore`: passed with zero warnings and
  errors. The PowerShell launcher parsed successfully, and its UTF-8 stdin
  transfer to a container was checked separately.

The authenticated launcher was not exercised end-to-end against an approved
API run in this check. This fixed-fixture demonstration is not a security
boundary for hostile or task-generated code. General execution, review,
publication, and production readiness remain unimplemented.

## Authenticated preview-runner integration verification: November 16, 2026

- Built and started the current application in a separate Compose project with
  its own disposable local PostgreSQL volume and the deterministic mock
  provider. The existing local stack and Neon database were not changed.
- `tests/e2e/test_runner_integration.py` passed end to end: sign-in, task and
  mock plan creation, exact-plan approval, preview creation and retrieval, then
  invocation of the PowerShell launcher and restricted Docker runner.
- The worker applied the approved fixed preview to a temporary clone of the
  pinned fixture and all three fixture tests passed.
- `python tests/e2e/test_runner.py`: 5 validation tests passed, including
  changed patch, missing final newline, changed baseline, and oversized input
  rejection.

Integration caught a byte-for-byte mismatch between the API preview's final
newline and the runner allowlist; the runner now checks the exact API output.
The workflow still executes only this fixed demonstration patch. Arbitrary
generated code, durable execution records, review, and publication remain
unimplemented.

## Phase 2 approval-gate verification: November 16, 2026

- Migration `006_execution_approval.sql` applied successfully to a fresh,
  isolated PostgreSQL volume. The existing local and Neon databases were not
  changed.
- API and Angular builds passed. `tests/e2e/test_preview.py` passed with
  approval concurrency, duplicate-decision, rejection, and hash/baseline
  mismatch checks.
- `tests/e2e/test_runner_integration.py` passed on an isolated mock stack:
  plan approval alone was rejected by the launcher before it built or started
  the worker; approving the exact preview then allowed only the fixed fixture
  patch and its three tests to run.
- `python tests/e2e/test_runner.py`: 5 validation tests passed.

This adds an explicit artifact approval, not a durable job queue or a
general-purpose worker. Task-generated code remains disabled; the existing
local-password identity and Docker-based fixture runner remain demonstration
only.

## Phase 2 approval UI browser verification: November 16, 2026

- Started a separate Compose project on the test ports with its own disposable
  PostgreSQL volume and checked the authenticated UI at `127.0.0.1:14200`.
- In the browser, created two plans, approved each plan, and created the fixed
  fixture preview. Approving the first exact preview showed the approved
  confirmation; rejecting the second showed the rejected state. No preview was
  executed.
- The configured OpenAI planner was used for both plans. Only generic task
  descriptions about the public fixture were submitted; no credentials or
  private repository content were included.
- This was an interactive Playwright browser check, not a committed automated
  browser test suite. The isolated test containers and database volume were
  removed afterward; the existing local stack and Neon database were not
  changed.

## Phase 2 durable control-plane verification: November 17, 2026

- `dotnet build services/api/FormationAI.Api.csproj --no-restore`: passed with
  zero warnings and errors.
- `tests/e2e/test_jobs.py` passed against a fresh disposable local PostgreSQL
  cluster and a local deterministic planner mock. Coverage includes
  idempotency, malformed and changed artifact identity, unsupported operations,
  concurrent claims and completion replay, output limits, cancellation races,
  and autonomous lease expiry through read-only status polling.
- `git diff --check` and Python syntax validation passed. The test services and
  disposable database were stopped and removed; the existing Neon database was
  not used.

This validates the durable control plane, not an isolated worker. A Linux/KVM
host was unavailable for this check, so workspace teardown, worker restart,
credential/network isolation, and generated-code execution remain unverified
and disabled.

## Nested KVM host check: November 18, 2026

The Google Cloud development VM reported nested virtualization enabled on an
Intel `c4-standard-2`. `scripts/check-kvm-host.sh` booted a minimal trusted
BusyBox guest with KVM, no virtual network device, and no guest disk, verified
its serial marker, and observed a clean shutdown. A missing dependency was
also rejected. Temporary guest files were removed after the check.

To repeat the check on a Linux host with QEMU, `cpio`, a statically linked
BusyBox, and passwordless sudo:

```sh
sh scripts/check-kvm-host.sh
```

The check uses sudo for QEMU and the host kernel, runs only its own trusted
guest, and is not an execution worker or an isolation/security review. It does
not validate workspace cleanup, worker recovery, credential isolation, or
execution of generated code.

## Fixture artifact preflight

The shared fixture policy was checked with `python tests/e2e/test_runner.py`,
including exact-patch acceptance and rejection of altered content, a
rehashed traversal patch, incorrect base or hash, unsupported operation or
policy version, malformed input, and the 64 KiB UTF-8 limit. The validated
fixed patch was also applied to a temporary clone of the bundled fixture and
its three tests passed locally. The Docker image was not rebuilt because the
local Docker engine was unavailable.

This preflight does not authenticate a claim, check its lease, bound the raw
HTTP response, start a guest, or dispatch jobs. It does not enable
task-generated execution.

## Job authorization regression: November 18, 2026

`tests/e2e/test_job_authorization.py` passed against a disposable loopback
PostgreSQL database, API, and local mock planner. It invalidated an execution
approval after queueing and verified that a fresh submission was rejected and
the queued job failed at claim time. It also checked that a simulated
foreign-owned job could not be read or cancelled, and that a fresh job could
not be created for a foreign-owned run.

This test mutates its database and must be run only against a fresh disposable
test stack, never the existing local or Neon database. Set `API_URL`,
`LOCAL_LOGIN_PASSWORD`, and `JOB_WORKER_TOKEN` for that stack, and set
`FORMATIONAI_TEST_DATABASE` to its `formationai_e2e_` plus 12 lowercase hex
database name and `FORMATIONAI_TEST_DATABASE_PORT` to its local PostgreSQL
port. Set `FORMATIONAI_TEST_PSQL` if `psql` is not on PATH. The test checks a
random database marker through the API before creating jobs.

The application still has only one local identity; simulated foreign-owned
records do not establish multi-user authentication or production authorization.

## Patch identity at the worker handoff

The API build, preview suite, and job lifecycle suite passed against fresh
disposable local PostgreSQL databases and a mock planner. The job
authorization regression also passed after deliberately changing stored patch
bytes before retrieval, approval, job creation, and claim. Mismatches and an
oversized UTF-8 patch were rejected; queued invalid jobs failed without a
lease. An exactly 64 KiB patch passed the size check. A changed task owner also
prevented a queued job from being claimed.

These checks do not protect against a database administrator rewriting the
patch and all associated identities and approvals, and they do not validate
an isolated worker.

## Fixed-preview output capture

`tests/e2e/test_runner.py` verifies active memory bounds while a command emits
32 MiB, the 12 KiB UTF-8 summary limit with invalid bytes, input delivery,
failure reporting, and timeout behavior. The fixed patch was also applied to
a temporary fixture clone and its three tests passed locally. This does not
validate output handling, descendant cleanup, or secret redaction for the
unimplemented isolated worker.

## Fixed-preview Docker recheck

The updated fixed-preview image was rebuilt under a temporary tag and run in
a restricted disposable container. The fixed patch applied and all three
fixture tests passed; the temporary image tag was removed. This validates only
the fixed demonstration, not a hostile-code boundary.

## Trusted QEMU probe foundation

`tests/e2e/test_qemu_probe.py` exercises process lifecycle behavior with a
fake QEMU executable in a non-root Linux container, including bounded output,
timeout, cancellation, process-group termination, sanitized environment, and
network-disabled arguments. Docker was a test environment, not the isolation
boundary. No real QEMU or guest was used in those tests.

On November 18, 2026, `scripts/check-qemu-probe.sh` also passed on the Google
Cloud nested-KVM development VM: the probe booted and shut down a trusted
BusyBox guest, then terminated running trusted guests on timeout and
cancellation. QEMU ran as the non-root OS Login user with temporary KVM group
access supplied by `sudo setpriv`; no permanent group membership was changed.
The host kernel was copied using non-interactive sudo because it was not
readable by that user. The guest had no configured NIC or disk. Temporary
guest files, IAP tunnel, and expiring SSH key were removed.

The repeatable probe check was extended and rerun on the same host. The trusted
guest observed only loopback, no PCI network-class device, and no attached
block device. As a negative control, an emulated PCI NIC attached only to an
isolated QEMU hub was detected and rejected by the guest. The boot, timeout,
and cancellation checks passed again. Temporary guest files, the IAP tunnel,
and the expiring SSH key were removed.

This is not a worker isolation or credential-denial test. The probe does not
claim jobs and does not establish security or generated-code execution
readiness.

## Guest image staging foundation

`tests/e2e/test_guest_images.py` passed in a non-root Linux container. It
checked pinned image hashes, bounded file sizes, source changes after staging,
symlink and FIFO rejection, and temporary-file cleanup on failure. The probe
tests also exercised staged images with a fake QEMU process. These tests do
not validate a Debian guest build, image provenance, same-account tampering,
crash cleanup, or a worker deployment.

## Debian-based diagnostic guest

On November 18, 2026, the AMD64 image pinned in the diagnostic Dockerfile was
exported and packaged on the KVM development VM. Two archive builds from the
same export on that host were byte-identical. The packaged initramfs and
running host kernel were staged through the SHA-256 helper; the non-root QEMU
probe booted the guest with 256 MiB and observed its Python readiness marker
and shutdown. The pins for this check were calculated from those local files,
not independently authenticated. Two focused builder tests passed on the host,
including repeatability and refusal to overwrite an existing output.

An initial full filesystem failed to unpack within 256 MiB; the builder now
selects the diagnostic runtime instead. The image is a trusted boot-only
diagnostic with a root init process, not an isolated job worker. It has not
been security-reviewed or checked for dependency vulnerabilities. The job
guest, kernel provenance, private authenticated tunnel, and security gates
remain outstanding. Temporary host files, SSH credentials, IAP tunnel, and
the diagnostic image tag were removed.

## Experimental fixed-fixture worker

- Thirteen supervisor tests passed in a non-root Linux container, covering
  pre-claim host and image failures, artifact rejection, heartbeat failure,
  cancellation, SIGTERM cleanup, output redaction, and a loopback mock API.
- The expanded supervisor suite passed 20 tests in a non-root, network-disabled
  Linux container. Recomputed-hash traversal and command-bearing patches,
  unsupported operations, and patches above 64 KiB were rejected without
  execution or completion. Untrusted extra command/path fields did not reach
  the fake QEMU invocation. Sparse kernel and initramfs files one byte above
  their respective 128 MiB and 512 MiB limits were rejected before a claim,
  with staging removed.
- A short job deadline terminated a fake QEMU process and removed staging
  before a failed result; an already expired deadline did not execute or
  complete. The test also verified the 90-second worker timeout cap. A
  subprocess with an OS-enforced one-byte file-size limit failed image staging
  with `EFBIG` before claiming and left no staged files. This is not a test of
  deployed CPU, memory, process, or disk quotas or general path containment.
- On November 20, 2026, the fixed-fixture supervisor and runner suites were
  rerun in a non-root, network-disabled container: 20 and 14 tests passed.
  The worker still accepts only the pinned patch and fixed operation; it has
  no general path/command enforcement. The Compose configuration has no
  worker service, and a read-only check on the development VM found no
  matching worker service or process. Deployed exhaustion testing remains
  blocked until the isolated worker and its host resource limits exist. The
  guest's 64-process limit, 64 MiB tmpfs, and QEMU's 256 MiB guest memory
  configuration are not evidence of host-level containment.
- Three workspace tests passed, including a real subprocess SIGKILL followed
  by stale-workspace reaping on restart, lock contention, and symlink rejection.
- Eight QEMU probe tests passed, including a subprocess SIGKILL that verified
  QEMU exits through parent-death signaling.
- The real-QEMU crash-recovery check passed on November 20, 2026:
  `tests/e2e/test_worker_qemu_crash_recovery.py --kernel <absolute-kernel>`.
  Running as a non-root user with temporary KVM group access, it killed only
  its test supervisor while real QEMU was active, verified the QEMU child
  exited, and confirmed restart recovery reaped the staged images. This
  exercised the production QEMU probe and workspace recovery code, not the
  fixture-worker CLI or API.
- Staged-image teardown was verified before reporting success, failure,
  timeout, and confirmed cancellation. SIGKILL/restart cleanup is covered by
  process-level tests.
- The Google Cloud development VM was force-stopped with
  `gcloud compute instances stop --no-graceful-shutdown`, then restarted. A
  synthetic process held the workspace lock with a staged marker and sleep
  child; after reboot, both old PIDs were gone while the stale staging
  directory persisted on the boot disk. Running the actual
  `worker_workspace` recovery code reaped that directory. This verified VM
  stop/restart workspace recovery, not a physical host failure or a live
  deployed worker/API job.
- A restarted supervisor simulation confirmed an unexpired claim is not
  re-executed and its staged images are removed. The disposable API job test
  now verifies that an expired lease fails, rejects the stale worker, and is
  not requeued to a worker using a new ID.
- `tests/e2e/test_jobs.py` passed against a fresh disposable Compose stack and
  database. The test confirmed the expired job was not claimed after restart;
  the isolated containers, network, and database volume were removed.
- On the Google Cloud KVM development VM, the worker claimed a job from a
  disposable local mock API, booted the fixed-fixture guest, ran the fixed
  tests, and reported success. A separately repackaged image with a modified
  fixture was rejected by the guest and reported failure. QEMU ran as a
  non-root user with temporary KVM group access; image pins were calculated
  locally, not independently authenticated.
- Image staging, QEMU probe, and runner regressions passed: 4, 8, and 14 tests
  respectively. The initramfs builder's 2 tests passed on the KVM host.
- A delivered SIGTERM killed the QEMU process group, cleaned staged images,
  avoided job completion, and returned the expected CLI exit code.

This is not real-API or IAP reverse-tunnel integration, a security review, or
an isolation test for hostile code. Physical host failure, recovery of a
deployed fixture-worker/API job, host-level resource containment, image
provenance, and deployment credential/network denial remain unverified.
Arbitrary generated-code execution remains disabled.

## Worker service template

On November 22, 2026, `tests/e2e/test_fixture_worker.py` passed all 23 tests
in a non-root Linux container with container networking disabled. The suite
covers persistent polling after an idle result and after processing a job,
alongside the existing fixed-fixture supervisor checks. Python syntax checks
and `git diff --check` also passed on the Windows host. The service unit passed
`systemd-analyze verify` in Debian 12 with systemd 252.

The new systemd unit is deployment configuration only. Parser validation does
not demonstrate that it can start or that its cgroup/IP restrictions, real
API, reverse tunnel, KVM device access, and deployed resource limits work on a
host. Those deployment checks remain open. It still runs only the exact fixed
fixture; generated-code execution remains disabled.

A read-only preflight of the existing Google Cloud KVM development host on
November 22 found Ubuntu 24.04.5, systemd 255, cgroup v2 with CPU, memory, and
process controllers, QEMU 8.2, and `/dev/kvm`. The `kvm` group exists, but the
interactive SSH account itself has no KVM access; the service unit grants that
group to the dedicated worker account. No worker files, guest images, or
worker environment file are installed there.

On November 22, `scripts/check-worker-systemd-host.sh` passed on that host
using a transient systemd service and the non-root OS Login account with the
`kvm` supplementary group. It confirmed the configured memory, swap, CPU, and
process cgroup values; successfully opened `/dev/kvm`; connected over loopback;
and verified that a listener on the VM's non-loopback address was unreachable
under the IP filter. No external endpoint was contacted. The transient unit was
collected and both temporary probe files were removed. This validates host
support for those controls, not the installed worker unit or service lifecycle.
The actual worker, guest images, credentials, and IAP reverse tunnel have not
been deployed or tested.

The fixed-fixture supervisor, workspace-recovery, and QEMU-probe regression
suites were rerun in a non-root Linux container with networking disabled:
23, 3, and 8 tests passed, respectively. These cover local success/failure/
timeout/cancellation cleanup and process/workspace recovery, not recovery of a
deployed worker or API job.

## Deployed worker preflight: December 3, 2026

The local checkout was clean at `e48801229eb56bba0c5a978d0a20b92c9e8212cb`.
No disposable Compose project was started and no task, preview, or job was
created because deployment preflight failed:

- The worker source installed on `formationai-kvm-dev` did not match the
  checkout's `fixture_worker.py`, including after line-ending normalization.
- The dedicated `formationai-worker` account could not read and write
  `/dev/kvm`.
- A request with a diagnostic invalid worker token through the existing IAP
  reverse forward returned HTTP 401. This verifies route reachability and
  rejection only; equality of the worker and API tokens was not verified.

The already-running worker process was stopped, its workstation tunnel process
was closed, and the VM reached `TERMINATED`. No existing Compose containers or
database volumes were changed. No job ID or execution result exists for this
attempt. The deployed worker/API integration and KVM service-account access
remain unverified; generated-code execution remains disabled.

## Deployed worker preflight follow-up: December 3, 2026

The VM was started only for read-only inspection and a transient systemd host
probe. Comparing the 11 tracked files under `services/worker` at commit
`e48801229eb56bba0c5a978d0a20b92c9e8212cb` with
`/opt/formationai/services/worker` found these bytewise SHA-256 differences:

| File | Pinned commit SHA-256 | Deployed SHA-256 |
|---|---|---|
| `services/worker/README.md` | `5cb19b0d9c6c470f6957e6f592bc8c62cd3103d042404944540a71c491ea47e5` | `4fc6036648cf238d86b6255c124740a5b828333bc43474a8c3888a9b112e05b2` |
| `services/worker/fixture_worker.py` | `454e8eb9a372bb252038f747212af560201a16869748da0df40d76d0f35cc88f` | `50a8b23c2aa9c7283699c50b305078f2622179473327d3f345cf46b8334b656a` |
| `services/worker/guest/Dockerfile` | `a35195b2103fac31ad50d0e3c9421ea3196712375cf466b4277536608d742f93` | `40489fa7f94a35c09cc8bbae9120256a06610778a15cacab95ef22c5f6a44c85` |
| `services/worker/guest/fixture.Dockerfile` | `ad93fd9707219f8e91ae6b182cd98dd618abaa6af8e014477000a6ebaef04dda` | `b5e4e8b44ebb04aefc785ffc8f99d8491c1428337936ac9c00d94c9b3f6d3217` |
| `services/worker/guest_images.py` | `97ab6c1d388d0ae5d430876e4fe5cc6545dbd2a1c4596d2890dde1210f84541a` | `f439e214cac11df4941212db9a67241674841f7eb6756c6f82bc86595b17c2e3` |
| `services/worker/parent_death_exec.py` | `785ee1913c2c3656546b12389606fa2521decf42f2c2569201f74ca08616dc54` | `796faa0e920c1aee6ea665e2244f7e34558c3878027a7978a4a85f3f49176e3c` |
| `services/worker/qemu_probe.py` | `f48b8ec9b5ae7ab5a59fd1bc41f8c5fd471bb3235861e662ada82d7d8d6e92fc` | `e8877b1ed1e8d753b13bd83ec0bddc315307ac67e00dfcb23ff18aefff694f7a` |
| `services/worker/systemd/formationai-worker.service` | `38e1e6862dad088dd96f8ae3f89cccebf7b43ef20a8f91d52b1cf9d92592d522` | `365ff96d18bff7da7e8a145468779978e648cd0c0da7546251555ed645827b9c` |
| `services/worker/worker_workspace.py` | `3eb5545fd2e685086495ffd08fe79db650bd0e84da2f3239715478b63283dfd7` | `7f9b22756833062af0c70cb27b5aec5ea988c9f26312e83018481b6a6111f694` |

The other two tracked files, `services/worker/guest/fixture_init.py` and
`services/worker/guest/init.py`, matched. The `fixture_worker.py` difference
also remained after removing carriage returns from the deployed file.

The installed unit's effective settings included `User=formationai-worker`,
`Group=formationai-worker`, `SupplementaryGroups=kvm`, `DevicePolicy=closed`,
and `DeviceAllow=/dev/kvm rw`. The pinned repository's transient host probe
passed with those group/device restrictions: the service account opened
`/dev/kvm`, resource limits were applied, loopback worked, and non-loopback
connections were denied. This did not start the installed worker service or
verify its API/tunnel integration.

The source mismatch remains a release blocker, so no worker was started and no
task, preview, or job was submitted. The transient probe files were removed,
the VM was returned to `TERMINATED`, and existing Compose containers and
volumes were left untouched. Generated-code execution remains disabled.

## Correction: worker comparison against the pinned commit

The preceding follow-up incorrectly labeled local working-tree hashes as
`e48801229eb56bba0c5a978d0a20b92c9e8212cb` hashes. Direct hashes of the Git
objects at that commit show that all 11 deployed worker files match exactly;
there are no content diffs against the pinned commit. The prior nine-file
mismatch table is retained above as an audit trail but is superseded by this
comparison.

| File | Pinned commit SHA-256 | Deployed SHA-256 |
|---|---|---|
| `services/worker/README.md` | `4fc6036648cf238d86b6255c124740a5b828333bc43474a8c3888a9b112e05b2` | `4fc6036648cf238d86b6255c124740a5b828333bc43474a8c3888a9b112e05b2` |
| `services/worker/fixture_worker.py` | `50a8b23c2aa9c7283699c50b305078f2622179473327d3f345cf46b8334b656a` | `50a8b23c2aa9c7283699c50b305078f2622179473327d3f345cf46b8334b656a` |
| `services/worker/guest/Dockerfile` | `40489fa7f94a35c09cc8bbae9120256a06610778a15cacab95ef22c5f6a44c85` | `40489fa7f94a35c09cc8bbae9120256a06610778a15cacab95ef22c5f6a44c85` |
| `services/worker/guest/fixture.Dockerfile` | `b5e4e8b44ebb04aefc785ffc8f99d8491c1428337936ac9c00d94c9b3f6d3217` | `b5e4e8b44ebb04aefc785ffc8f99d8491c1428337936ac9c00d94c9b3f6d3217` |
| `services/worker/guest/fixture_init.py` | `52ccf4aafa15f25345abd499b5d17d6de213d57256a9c5e1a7a2259874144834` | `52ccf4aafa15f25345abd499b5d17d6de213d57256a9c5e1a7a2259874144834` |
| `services/worker/guest/init.py` | `cf7670ca806367acd5979d57c4eeaa64f6ed83201df9e54cfd8ee2fc26993aa9` | `cf7670ca806367acd5979d57c4eeaa64f6ed83201df9e54cfd8ee2fc26993aa9` |
| `services/worker/guest_images.py` | `f439e214cac11df4941212db9a67241674841f7eb6756c6f82bc86595b17c2e3` | `f439e214cac11df4941212db9a67241674841f7eb6756c6f82bc86595b17c2e3` |
| `services/worker/parent_death_exec.py` | `796faa0e920c1aee6ea665e2244f7e34558c3878027a7978a4a85f3f49176e3c` | `796faa0e920c1aee6ea665e2244f7e34558c3878027a7978a4a85f3f49176e3c` |
| `services/worker/qemu_probe.py` | `e8877b1ed1e8d753b13bd83ec0bddc315307ac67e00dfcb23ff18aefff694f7a` | `e8877b1ed1e8d753b13bd83ec0bddc315307ac67e00dfcb23ff18aefff694f7a` |
| `services/worker/systemd/formationai-worker.service` | `365ff96d18bff7da7e8a145468779978e648cd0c0da7546251555ed645827b9c` | `365ff96d18bff7da7e8a145468779978e648cd0c0da7546251555ed645827b9c` |
| `services/worker/worker_workspace.py` | `7f9b22756833062af0c70cb27b5aec5ea988c9f26312e83018481b6a6111f694` | `7f9b22756833062af0c70cb27b5aec5ea988c9f26312e83018481b6a6111f694` |

The deployed directory had no usable Git metadata:
`git -C /opt/formationai rev-parse HEAD` returned `unavailable`. A deployed
`git status` was therefore not obtained, so the overall checkout commit and
status cannot be determined; the worker subtree itself matches the pinned
commit.

The loaded service settings were `User=formationai-worker`,
`Group=formationai-worker`, `SupplementaryGroups=kvm`, and
`DevicePolicy=closed`. Effective `DeviceAllow` entries included `/dev/kvm rw`,
`/dev/null rw`, and `char-rtc r`. KVM access was tested in the pinned
repository's transient systemd service probe, with the worker user,
supplementary `kvm` group, closed device policy, and `/dev/kvm rw` allow rule;
it passed. The earlier direct Unix-account check omitted the supplementary
group and was not a test of the service context.

The VM remains `TERMINATED`; the worker and reverse tunnel remain stopped. No
job was submitted, and no VM changes were made during this correction.

## Disposable fixed-fixture verification preflight: December 3, 2026

The current checkout was `af2f3786c232ecb3c3bf656dfd4c8651473af1f6`. The only
worktree change was this verification record. The API, Compose, worker, and
fixture-policy source paths reviewed for compatibility had no differences from
`e48801229eb56bba0c5a978d0a20b92c9e8212cb`; their fixed-fixture routes,
approval gates, and worker claim/heartbeat/completion contracts were reviewed
statically.

The run stopped at the token gate. Hash-only comparisons did not confirm that
the worker token in `/etc/formationai/worker.env` matched the token configured
in either existing local API container or the local `.env.phase2` source. No
token or hash was displayed. Since equality could not be confirmed, no tunnel
or worker was started, and no task, preview, or job was created.

The VM was briefly started for this preflight. The installed worker service
remained inactive and disabled; its effective user/group, supplementary KVM
group, device policy, and `/dev/kvm` allow rule matched the pinned unit. The
VM was stopped and verified `TERMINATED`. No disposable Compose containers or
volumes were created, and no existing containers or volumes were changed.
Temporary preflight files were removed. The Phase 2 checklist remains open;
there is no job result or job ID, and generated-code execution remains
disabled. Incremental cloud billing was not queried.

## Controlled fixed-fixture attempt: December 3, 2026

The checkout HEAD was
`af2f3786c232ecb3c3bf656dfd4c8651473af1f6`; the only worktree modification
was this verification record. Static review found no API, Compose, worker, or
fixture-policy source differences from worker commit
`e48801229eb56bba0c5a978d0a20b92c9e8212cb`, and the documented worker/API
routes and fixed-fixture request/response contracts aligned.

A uniquely named disposable Compose project,
`formationai-fixed-run-b5bdbdf4`, was started with the mock planner, its own
PostgreSQL volume, and API bound only to `127.0.0.1:18080`. PostgreSQL and the
planner had no published host ports. A read-only query found zero queued or
running jobs before the VM was started.

The disposable API's configured worker-token hash did not match the hash
obtained from the worker environment file. Neither value nor either hash was
displayed. The VM had to be started briefly to perform this check because it
was terminated; the service remained inactive/disabled with zero restarts.
The mismatch stopped the run before opening a tunnel or starting the worker.
No task, preview, or job was created, and no Phase 2 checklist item was
completed.

The VM was returned to `TERMINATED`. Only this run's Compose project and
PostgreSQL volume were removed; no pre-existing containers or volumes were
changed. Temporary credentials and the Compose override were removed. No job
ID or result exists. Incremental cloud billing was not queried, and
generated-code execution remains disabled.

## Controlled fixed-fixture attempt blocked before job submission: December 3, 2026

The checkout was `af2f3786c232ecb3c3bf656dfd4c8651473af1f6`; the deployed
worker source was previously verified against
`e48801229eb56bba0c5a978d0a20b92c9e8212cb`. Static review confirmed the API's
fixed-preview and job routes match the worker contract. No application source
was changed.

A fresh Compose project, `formationai-fixedverify-20260618-9a7f3b2c`, used a
new PostgreSQL volume, the mock planner, no published PostgreSQL or planner
ports, and an API bound only to `127.0.0.1:18180`. A process-only random
database password was used; `.env.phase2` was not modified. The API became
ready, and a read-only database query found zero queued or running jobs. The
pre-existing `formationai-fixed-run-dfee772c` project on port 18080 was left
untouched.

The first hash-only token comparison during this attempt reported a mismatch.
A subsequent exact in-memory comparison confirmed that `.env.phase2`, the
effective Compose configuration, `/etc/formationai/worker.env`, and the
running disposable API container all had the same worker token. No token or
hash was displayed or logged, and the VM's worker token was not changed.

An initial tunnel invocation did not establish the reverse forward. The
PuTTY-compatible retry bound the reverse endpoint to VM loopback
`127.0.0.1:18080` and forwarded to workstation loopback
`127.0.0.1:18180`; a claim request using only a diagnostic invalid token
returned HTTP 401. The worker was not started before this route check.

The installed worker service did not pass its health gate. The start and
observation command returned nonzero; the subsequent service state was
`inactive/dead`, `MainPID=0`, and `NRestarts=0`. Systemd reported
`NeedDaemonReload=yes`; the effective loaded settings showed
`User=formationai-worker`, `Group=formationai-worker`,
`SupplementaryGroups=kvm`, `DevicePolicy=closed`, and `/dev/kvm rw`. No
daemon reload was run. The available journal tail contained start/stop events
ending in SIGTERM (`status=143`) at 10:14 UTC, but did not establish a
contemporaneous healthy polling interval for this attempt. The worker was
stopped and no task, preview, or job was created; the queue remained empty.

Cleanup completed: the tunnel was closed, the VM was verified `TERMINATED`,
and only this attempt's Compose containers and PostgreSQL volume were removed.
The existing Compose project and its volumes remained untouched, and the
temporary Compose override was removed. Port 18180 was free afterward. The
Phase 2 checklist remains open; no job ID or terminal result exists.
Incremental cloud billing was not queried, so the exact spend against the
reported $22 headroom is unverified. Generated-code execution remains
disabled.

## Local container regression: December 14, 2026

The fixed-fixture worker, guest image staging, workspace recovery, and QEMU
probe unit suites passed 38 tests under a non-root Linux container with no
network access. The QEMU tests used fake executables, not a KVM guest. The
container had no `/dev/kvm`; this does not validate the deployed systemd
service, real worker/API integration, or an untrusted-code boundary.

The full planner suite passed three tests inside the orchestrator image with
external calls stubbed and container networking disabled. The job
authorization suite passed against a separate disposable PostgreSQL instance,
API, and mock planner; it verified stale approvals, changed artifacts, and
cross-owner access. Its temporary database contains test records and is not
suitable for a fresh rerun. Existing databases were not used for this suite.

Phase 2's deployment and security review gates remain open, and generated-code
execution remains disabled.

## KVM service preflight: December 14, 2026

The stopped development VM was started for a bounded service preflight.
The first IAP SSH attempt closed before the host could be inspected; the VM
was stopped. A second start with a boot-readiness delay reached the host.
Systemd reported the worker unit loaded, disabled, and inactive with
`MainPID=0`, `NRestarts=0`, and `NeedDaemonReload=no`. The KVM device, worker
source, and worker environment file were present. Neither the service nor the
reverse tunnel was started, and no credentials were changed or jobs created.
The VM was stopped and verified `TERMINATED` after each attempt.

A local dry run produced a PuTTY-compatible reverse-tunnel command, but no
tunnel was opened or validated. Actual cloud spend was not queried. These
checks do not establish worker health, real API integration, or isolation;
the Phase 2 deployment and security review gates remain open.

## KVM tunnel readiness attempts: December 15, 2026

Two bounded attempts used the stopped development VM and the disposable local
test database, whose queued and running job count was zero. The first stopped
before API setup because SSH argument quoting broke the remote token check.
The second reached the host and started a temporary API configured for the
existing worker token, without modifying the worker environment file. Its
reverse-tunnel readiness probe failed, so the worker was not started and no
job was submitted. The probe did not establish the failure's cause.

After each attempt the VM was verified `TERMINATED`. The temporary API was
removed, no task-specific IAP tunnel process remained, and the disposable
database still had no queued or running jobs. The existing disposable stack
was left running. Actual cloud spend was not queried; published VM compute
pricing excludes additional charges. Deployed service, real worker/API job,
and security review gates remain open.

## Transient host probe: December 16, 2026

The operator copied the updated probe scripts to a temporary directory on the
development VM and ran the transient systemd host check. The first attempt
failed because the worker account could not traverse the directory. After
the operator allowed traversal and script reads, the probe reported success:
memory, CPU, process, and 512 MiB per-file limits were applied; the worker
account opened `/dev/kvm`; loopback connections succeeded; and a connection
to a non-loopback local listener was denied.

This is operator-reported transient-service evidence, not a validation of the
installed worker, its tunnel, API integration, aggregate disk quota, or
isolation of untrusted code. No job was executed by the probe. The latest
reported VM status was running; its subsequent status and temporary-file
cleanup have not been verified. Generated-code execution remains disabled.

A subsequent read-only systemd query reported the installed worker inactive,
with no main process or restarts and no pending daemon reload. Its loaded
file-size limit was unlimited and its inaccessible-path list empty, so the
updated unit was not verified as installed. The query also showed systemd
reports multiple device entries separately and normalizes network ranges;
the local preflight was updated to handle those forms. It has not yet been
validated against the updated installed unit on the host.

The operator reported that `/run/docker.sock`, `/var/run/docker.sock`, and
`/var/lib/docker` were absent. A transient systemd test with
`InaccessiblePaths=/run/docker.sock` exited with status 226 before running
`/usr/bin/true`. Consequently the proposed unit's mandatory inaccessible-path
settings are a deployment blocker on this host. Do not install or start the
updated unit until the path policy is redesigned and validated without
weakening Docker-access denial. The installed worker was not changed by this
transient test.
