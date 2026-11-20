# Experimental fixed-fixture worker

`fixture_worker.py` is an opt-in, single-claim supervisor for the exact fixed
preview only. It checks non-root Linux, KVM and QEMU availability, stages
operator-pinned images before claiming, validates the claimed artifact,
heartbeats during execution, and confirms cancellation. It removes staged
images before reporting completion and publishes only fixed result summaries,
not guest output. A failed heartbeat stops execution without completion.
SIGINT and SIGTERM trigger graceful QEMU and staged-image cleanup; a forced
worker kill sends a Linux parent-death signal to QEMU. Private staged
workspaces are reaped under an exclusive lock for that root when the worker
restarts. The default private root is `<tempdir>/formationai-worker-<uid>`;
`TMPDIR` can select a persistent test root. A host failure still relies on
restart recovery and job-lease expiry.
Guest serial output is checked only for the exact success marker and is never
sent to the API; QEMU receives no worker environment variables. This has been
tested only for the fixed-fixture worker.

The guest in `guest/fixture.Dockerfile` contains the fixed fixture and patch.
It checks their identities, performs the exact known transformation (not a
general patch application), verifies the transformed hashes, and runs the
fixed tests as a non-root guest user in a bounded tmpfs. The guest init itself
runs as root. The success marker is trustworthy only when the kernel and guest
images are trusted; hashes alone do not authenticate their provenance.

Build the guest from the repository root with
`docker build --platform linux/amd64 -f services/worker/guest/fixture.Dockerfile -t <unique-tag> .`.
Export a newly created container and package it with the trusted-export
builder described below. On a non-root Linux KVM host, the disposable mock
integration can be run with:

```sh
python3 tests/e2e/test_worker_kvm_integration.py \
  --kernel <absolute-kernel> --kernel-sha256 <kernel-sha256> \
  --initramfs <absolute-initramfs> --initramfs-sha256 <initramfs-sha256>
```

The worker CLI requires `--experimental-fixed-fixture`, `--api-port`,
`--worker-id`, and the same kernel and initramfs options. Its loopback API
token comes from `JOB_WORKER_TOKEN`; do not put credentials in the guest.
It has not been tested with the real API or the proposed reverse tunnel and
is not a deployable service. An invalid claimed artifact or a communication
failure is not completed; the API lease must expire.

## Trusted QEMU probe foundation

`qemu_probe.run_probe` starts an operator-supplied trusted diagnostic kernel
and initramfs on non-root Linux, using KVM, no guest NIC or disk, fixed QEMU
arguments, parent-death signaling, a cleared environment, bounded
serial output, and a deadline.
Cancellation and cleanup terminate the QEMU process group. A normal exit
reports QEMU's exit code; it does not prove that the guest booted successfully.
Errors starting the process or cleaning it up are surfaced to the caller.

The caller must supply trusted absolute paths and have access to `/dev/kvm`.
For a repeatable trusted-guest smoke test, run `sh scripts/check-qemu-probe.sh`
from the repository root on a non-root Linux account with KVM access. It
requires Python 3, QEMU, `cpio`, a statically linked BusyBox, and the running
host kernel. If the kernel is not readable, it uses non-interactive sudo only
to copy that kernel into its temporary directory. The test boots a guest,
checks its visible network and block devices, verifies the network check detects
an emulated PCI NIC connected only to an isolated QEMU hub, and tests timeout
and cancellation against a second guest that sleeps.

To test recovery from an abrupt worker-process death with real QEMU, run
`python3 tests/e2e/test_worker_qemu_crash_recovery.py --kernel <absolute-kernel>`
as a non-root KVM user. It builds a temporary sleep-only initramfs from the
host's BusyBox, kills only its own worker process, verifies the real QEMU child
exits, then starts the workspace recovery code and checks that staging is
reaped. This is a process-crash test, not a physical-host failure, deployed
service, or real API job test.

`guest_images.stage_guest_images` stages a kernel and initramfs in a private
temporary directory, checks each against an operator-pinned SHA-256, and
removes the copies when the context exits. It rejects final-component
symlinks, non-regular or empty files, kernels over 128 MiB, and initramfs
images over 512 MiB. The probe does not automatically invoke this staging
step; callers must retain the context while the probe uses the staged paths.
Hashes establish integrity only if the pins come from a trusted source; they
do not establish image provenance. Other processes under the same host account
can potentially alter the staged copies, and abrupt supervisor or host
failure can leave temporary files behind.

The pinned AMD64 Debian-based image in `guest/Dockerfile` is a boot-only
diagnostic, not the job guest. It starts Python as root, prints a fixed marker,
and powers off; it accepts no jobs. Build it from the repository root with
`docker build --platform linux/amd64 -f services/worker/guest/Dockerfile -t <unique-tag> .`.
Export a newly created container using `docker export --output <tar> <container-id>`,
then remove that container. On non-root Linux, run
`sh scripts/build-diagnostic-initramfs.sh <absolute-trusted-tar> <new-absolute-output>`.
This needs GNU `tar`, `cpio`, `gzip`, and coreutils. It accepts only a trusted
root filesystem export; it is not a safe unpacker for untrusted archives. It
selects the diagnostic runtime, normalizes archive metadata, refuses to
overwrite an output, and prints its SHA-256. Pin the resulting hash and the
separate kernel hash from a trusted source; the host kernel is not built or
pinned by this script.

The selected control-plane path is a workstation-initiated SSH reverse tunnel
over IAP, with the API kept on loopback. The worker's authenticated loopback
client has only been tested against a disposable mock; the tunnel to the real
API has not been implemented or validated.

This is not validated against the real API or job queue. It is not a security
boundary for untrusted guests or generated code: image provenance, host
sandboxing, resource enforcement, output redaction, physical-host failure
recovery, deployed fixture-worker/API recovery, and deployment isolation have
not been established. Process groups do not contain processes that deliberately
leave the group. Do not put credentials in the guest or treat its serial output
as safe to publish.
