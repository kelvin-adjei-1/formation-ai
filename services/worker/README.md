# Experimental fixed-fixture worker

`fixture_worker.py` is an opt-in supervisor for the exact fixed preview only.
It checks non-root Linux, KVM and QEMU availability, stages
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

## Host service template

`systemd/formationai-worker.service` runs the fixed-fixture supervisor as a
continuously polling, non-root service. It uses a dedicated account with
device access limited to `/dev/kvm` and `/dev/null`, a persistent private
state directory, loopback-only IP filtering, and systemd CPU, memory, process,
and device limits. It explicitly makes Docker socket and Docker state paths
inaccessible. The supervisor sleeps between empty queue polls; systemd
restarts it after an unexpected error. Its QEMU subprocess receives a cleared
environment and no guest network device. The CLI remains one-shot unless
`--continuous` is supplied. The continuous supervisor retains its validated
image staging while idle and removes it before recording a job's completion.

This template is not a general generated-code sandbox. It accepts only the
exact fixed fixture and has not been validated on a deployed host. Host-level
disk quotas, image provenance, cgroup enforcement, tunnel availability, and
worker/API recovery must be verified before treating it as an execution
boundary. Generated-code execution must remain disabled.

For a disposable Debian 12 or Ubuntu 24.04 AMD64 KVM host with systemd 252 or
newer and cgroup v2, install Python 3 and QEMU
(`/usr/bin/qemu-system-x86_64`), and verify that the host exposes `/dev/kvm`:

1. Install the project as root-owned, read-only files under
   `/opt/formationai`. Install the trusted kernel and initramfs under
   `/opt/formationai/guest`; independently verify their provenance and record
   their SHA-256 pins.
2. Create the `formationai-worker` service account with a primary group of the
   same name. The account must be non-root; the unit grants it only the `kvm`
   supplementary group for `/dev/kvm` access. Do not grant it sudo or other
   privileged groups. For a new host:

   ```sh
   sudo groupadd --system formationai-worker
   sudo useradd --system --gid formationai-worker \
     --home-dir /nonexistent --shell /usr/sbin/nologin formationai-worker
   getent group kvm
   stat -c '%A %U %G %n' /dev/kvm
   ```

   systemd creates the private persistent state directory from the unit's
   `StateDirectory` setting.
3. Create `/etc/formationai/worker.env` as a root-owned mode-0600 file:

   ```text
   API_PORT=18080
   WORKER_ID=formationai-kvm-01
   KERNEL_PATH=/opt/formationai/guest/vmlinuz
   KERNEL_SHA256=<trusted-kernel-sha256>
   INITRAMFS_PATH=/opt/formationai/guest/initramfs.cpio.gz
   INITRAMFS_SHA256=<trusted-initramfs-sha256>
   JOB_WORKER_TOKEN=<worker-token>
   ```

   Set `JOB_WORKER_TOKEN` to the worker secret generated in the local
   `.env.phase2` file and configured for the API. Copy it through a secure
   channel; do not commit or log this file. After changing the token in
   `.env.phase2`, recreate the Compose API container so it receives the new
   value, and update and restart the worker with that same token.
4. Install the unit at
   `/etc/systemd/system/formationai-worker.service`, reload systemd, then
   verify it:

   ```sh
   sudo install -o root -g root -m 0644 \
     /opt/formationai/services/worker/systemd/formationai-worker.service \
     /etc/systemd/system/formationai-worker.service
   sudo systemctl daemon-reload
   systemd-analyze verify /etc/systemd/system/formationai-worker.service
   ```
5. From the trusted workstation that runs the local API, establish the
   workstation-initiated IAP SSH reverse forward before starting the worker:

   ```sh
   gcloud compute ssh <worker-vm> --project <project> --zone <zone> \
     --tunnel-through-iap -- \
     -o ExitOnForwardFailure=yes -N \
     -R 127.0.0.1:18080:127.0.0.1:5080
   ```

   This binds the API forward to the worker VM's loopback only; do not expose
   port 18080 through a VM firewall rule. Keep the tunnel process supervised
   separately and stop the worker if the tunnel is lost.
6. With the tunnel available, enable and start the worker:
   `sudo systemctl enable --now formationai-worker.service`.

After starting the service, run `python3 scripts/check_worker_service.py` on
the host. This read-only check observes the service for 15 seconds and fails
if systemd requires a reload, the service is not running, its process or
restart count changes, or required effective service-hardening properties
differ from the unit policy, including the 512 MiB per-file size limit. This
per-file limit is not an aggregate disk quota. It does not start the service,
verify API polling or prove isolation. If a reload is needed, investigate the
unit changes before running `sudo systemctl daemon-reload`; the reload alone
does not restart an already-running worker or apply changed environment
settings to it.

The worker's `IPAddressDeny`/`IPAddressAllow` restrictions require functional
systemd IP filtering on cgroup v2. Verify the unit, loopback API access,
rejection of external worker connections, KVM access, cgroup resource limits,
and service restart/stop behavior on the target VM. The transient host probe
below validates several host controls, but the installed-service and tunnel
checks have not passed. Do not use the existing shared Neon database for tests.

Before installing the worker unit, the systemd host controls can be checked
with a short-lived transient service that runs no job:

```sh
sudo sh scripts/check-worker-systemd-host.sh formationai-worker
```

The probe applies the unit's device, network, CPU, memory, process, and
per-file size limits to the specified non-root account. It verifies those
effective values, opens `/dev/kvm`, connects over loopback, and confirms a
connection to a temporary listener on the host's non-loopback address is
denied. No external endpoint is contacted. systemd removes the transient unit
after it exits. This checks host support for these controls; it does not
validate the installed worker unit, aggregate disk quota, API tunnel,
credential isolation, or an untrusted-code boundary.

The guest in `guest/fixture.Dockerfile` contains the fixed fixture and patch.
It checks their identities, performs the exact known transformation (not a
general patch application), verifies the transformed hashes, and runs the
fixed tests as a non-root guest user in a bounded tmpfs. The guest init itself
runs as root. The success marker is trustworthy only when the kernel and guest
images are trusted; hashes alone do not authenticate their provenance.

Build and package the fixture guest from the repository root:

```sh
docker build --platform linux/amd64 \
  -f services/worker/guest/fixture.Dockerfile -t <unique-tag> .
container=$(docker create <unique-tag>)
docker export --output <absolute-trusted-export.tar> "$container"
docker rm "$container"
sh scripts/build-fixture-initramfs.sh \
  <absolute-trusted-export.tar> <new-absolute-initramfs.cpio.gz>
sha256sum <new-absolute-initramfs.cpio.gz>
```

The fixture packager requires the regular `app.py`, `test_app.py`, and
`preview.patch` files produced by the Dockerfile and emits a reproducible,
root-owned CPIO archive. It unpacks only a trusted export created from this
repository's pinned fixture Dockerfile; it is not a safe unpacker for
untrusted archives, and the archive hash does not authenticate the base image
or build provenance. Record image and kernel hashes from an independently
trusted source before using them as worker pins. The diagnostic guest uses
the separate `scripts/build-diagnostic-initramfs.sh` entry point.

On a non-root Linux KVM host, the disposable mock integration can be run with:

```sh
python3 tests/e2e/test_worker_kvm_integration.py \
  --kernel <absolute-kernel> --kernel-sha256 <kernel-sha256> \
  --initramfs <absolute-initramfs> --initramfs-sha256 <initramfs-sha256>
```

The worker CLI requires `--experimental-fixed-fixture`, `--api-port`,
`--worker-id`, and the same kernel and initramfs options. Its loopback API
token comes from `JOB_WORKER_TOKEN`; do not put credentials in the guest.
The systemd unit is deployment plumbing for this fixed-fixture supervisor;
it has not been tested with the real API or the proposed reverse tunnel.
An invalid claimed artifact or a communication failure is not completed; the
API lease must expire.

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
This and the fixture packager share a deterministic archive builder. It needs
GNU `tar`, `cpio`, `gzip`, and coreutils, accepts only a trusted root filesystem
export, normalizes archive metadata, refuses to overwrite an output, and prints
its SHA-256. Pin the resulting hash and the separate kernel hash from a trusted
source; the host kernel is not built or pinned by this script.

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
