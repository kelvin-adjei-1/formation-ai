"""Verify real QEMU parent-death and workspace recovery on a Linux KVM host."""
import argparse
import hashlib
import multiprocessing
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services" / "worker"))
import guest_images
import qemu_probe
from worker_workspace import LOCK_NAME, worker_workspace


QEMU = Path("/usr/bin/qemu-system-x86_64")


def _build_sleeping_initramfs(directory):
    busybox = shutil.which("busybox")
    cpio = shutil.which("cpio")
    gzip = shutil.which("gzip")
    if not busybox or not cpio or not gzip:
        raise RuntimeError("The test requires BusyBox, cpio, and gzip.")

    root = directory / "guest"
    (root / "bin").mkdir(parents=True)
    (root / "proc").mkdir()
    (root / "sys").mkdir()
    shutil.copyfile(busybox, root / "bin" / "busybox")
    (root / "bin" / "busybox").chmod(0o755)
    init = root / "init"
    init.write_text(
        "#!/bin/busybox sh\n"
        "/bin/busybox mount -t proc proc /proc\n"
        "/bin/busybox mount -t sysfs sysfs /sys\n"
        "/bin/busybox echo FORMATIONAI_QEMU_CRASH_TEST_RUNNING\n"
        "/bin/busybox sleep 180\n"
        "/bin/busybox poweroff -f\n",
        encoding="utf-8",
    )
    init.chmod(0o755)

    archive = directory / "initramfs.cpio"
    entries = b"bin\nbin/busybox\nproc\nsys\ninit\n"
    with archive.open("wb") as output:
        subprocess.run(
            [cpio, "-o", "-H", "newc"],
            cwd=root,
            input=entries,
            stdout=output,
            stderr=subprocess.DEVNULL,
            check=True,
        )
    initramfs = directory / "initramfs.cpio.gz"
    with initramfs.open("wb") as output:
        subprocess.run(
            [gzip, "-n", "-9", "-c", str(archive)],
            stdout=output,
            check=True,
        )
    return initramfs


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(64 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _worker(kernel, initramfs, root, ready):
    with worker_workspace(root) as workspace:
        with guest_images.stage_guest_images(
            kernel, _sha256(kernel), initramfs, _sha256(initramfs),
            workspace_root=workspace,
        ) as images:
            ready.write_text(str(images.kernel.parent), encoding="utf-8")
            qemu_probe.run_probe(images.kernel, images.initramfs, timeout=120)


def _qemu_pid(stage, worker_pid=None):
    stage_bytes = os.fsencode(stage)
    qemu_bytes = os.fsencode(QEMU)
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal():
            continue
        try:
            arguments = (process / "cmdline").read_bytes().split(b"\0")
            fields = (process / "stat").read_text().rsplit(") ", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError, IndexError):
            continue
        if (
            arguments and arguments[0] == qemu_bytes
            and any(stage_bytes in argument for argument in arguments)
            and (worker_pid is None or int(fields[1]) == worker_pid)
            and fields[0] != "Z"
        ):
            return int(process.name)
    return None


def _wait_for_qemu(stage, worker):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if worker.exitcode is not None:
            raise RuntimeError(f"Worker exited before QEMU became active: {worker.exitcode}")
        pid = _qemu_pid(stage, worker.pid)
        if pid is not None:
            return pid
        time.sleep(0.05)
    raise RuntimeError("Real QEMU did not become active within 20 seconds.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != "linux" or os.geteuid() == 0:
        raise RuntimeError("Run this check as a non-root Linux user.")
    if not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise RuntimeError("The test user needs read/write access to /dev/kvm.")
    if not args.kernel.is_absolute() or not args.kernel.is_file():
        raise ValueError("Kernel path must be an absolute file.")
    if not QEMU.is_file():
        raise RuntimeError(f"QEMU is unavailable: {QEMU}")

    with tempfile.TemporaryDirectory(prefix="formationai-qemu-crash-") as directory:
        test_root = Path(directory)
        initramfs = _build_sleeping_initramfs(test_root)
        worker_root = test_root / "worker-root"
        ready = test_root / "staging-path"
        worker = multiprocessing.get_context("fork").Process(
            target=_worker,
            args=(args.kernel, initramfs, worker_root, ready),
        )
        qemu_pid = None
        try:
            worker.start()
            deadline = time.monotonic() + 10
            while not ready.exists() and worker.exitcode is None and time.monotonic() < deadline:
                time.sleep(0.05)
            if not ready.exists():
                raise RuntimeError("Worker did not stage the trusted guest images.")
            stage = Path(ready.read_text(encoding="utf-8"))
            qemu_pid = _wait_for_qemu(stage, worker)
            os.kill(worker.pid, signal.SIGKILL)
            worker.join(timeout=5)
            if worker.is_alive() or worker.exitcode != -signal.SIGKILL:
                raise RuntimeError("Worker was not terminated by SIGKILL as expected.")

            deadline = time.monotonic() + 10
            while _qemu_pid(stage) is not None and time.monotonic() < deadline:
                time.sleep(0.05)
            if _qemu_pid(stage) is not None:
                raise RuntimeError(f"QEMU PID {qemu_pid} outlived its worker.")
            if not stage.is_dir():
                raise RuntimeError("SIGKILL unexpectedly removed the staged workspace.")

            with worker_workspace(worker_root):
                pass
            leftovers = [entry.name for entry in worker_root.iterdir() if entry.name != LOCK_NAME]
            if leftovers:
                raise RuntimeError(f"Worker restart left stale entries: {leftovers}")
            print(f"PASS: SIGKILLed worker {worker.pid}; real QEMU {qemu_pid} exited; restart reaped staging.")
        finally:
            if worker.is_alive():
                os.kill(worker.pid, signal.SIGKILL)
                worker.join(timeout=5)
            if qemu_pid is not None and _qemu_pid(stage) == qemu_pid:
                os.kill(qemu_pid, signal.SIGKILL)


if __name__ == "__main__":
    main()
