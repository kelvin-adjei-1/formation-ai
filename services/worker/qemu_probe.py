"""Run an operator-supplied trusted diagnostic guest, never a job."""
from dataclasses import dataclass
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import threading
import time
from typing import Literal

MAX_OUTPUT_BYTES = 12 * 1024


@dataclass(frozen=True)
class ProbeResult:
    outcome: Literal["exited", "timed_out", "cancelled"]
    exit_code: int | None
    output: str


def run_probe(
    kernel: Path,
    initramfs: Path,
    *,
    qemu: Path = Path("/usr/bin/qemu-system-x86_64"),
    timeout: float = 60,
    cancel: threading.Event | None = None,
) -> ProbeResult:
    if sys.platform != "linux" or os.geteuid() == 0:
        raise RuntimeError("The QEMU probe requires a non-root Linux account.")
    if not 0 < timeout <= 120:
        raise ValueError("The probe timeout must be greater than zero and at most 120 seconds.")
    for path in (qemu, kernel, initramfs):
        if not path.is_absolute() or not path.is_file():
            raise ValueError("QEMU and trusted guest image paths must be absolute files.")
    if cancel is not None and cancel.is_set():
        return ProbeResult("cancelled", None, "")

    arguments = [
        str(qemu), "-machine", "q35,accel=kvm", "-cpu", "host", "-smp", "1",
        "-m", "256", "-nodefaults", "-nic", "none", "-display", "none",
        "-serial", "stdio", "-monitor", "none", "-no-reboot",
        "-kernel", str(kernel), "-initrd", str(initramfs),
        "-append", "console=ttyS0 quiet panic=-1",
    ]
    launcher = Path(__file__).with_name("parent_death_exec.py")
    if not launcher.is_file():
        raise RuntimeError("The QEMU parent-death launcher is unavailable.")
    arguments = [
        sys.executable, str(launcher), str(os.getpid()), *arguments,
    ]
    process = subprocess.Popen(
        arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, close_fds=True, start_new_session=True,
        cwd="/", env={"PATH": "/usr/bin:/bin", "LANG": "C"},
    )
    assert process.stdout is not None
    deadline = time.monotonic() + timeout
    tail = bytearray()
    outcome: Literal["exited", "timed_out", "cancelled"] = "exited"
    try:
        with process.stdout, selectors.DefaultSelector() as selector:
            os.set_blocking(process.stdout.fileno(), False)
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                if cancel is not None and cancel.is_set():
                    outcome = "cancelled"
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    outcome = "timed_out"
                    break
                for key, _ in selector.select(min(remaining, 0.1)):
                    chunk = os.read(key.fd, 8192)
                    if not chunk:
                        selector.unregister(key.fileobj)
                    else:
                        tail.extend(chunk)
                        if len(tail) > MAX_OUTPUT_BYTES:
                            del tail[:-MAX_OUTPUT_BYTES]
                exited = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                if exited is not None and not selector.get_map():
                    break
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()

    text = bytes(tail).decode("utf-8", errors="replace")
    output = text.encode("utf-8")[-MAX_OUTPUT_BYTES:].decode("utf-8", errors="ignore")
    return ProbeResult(outcome, process.returncode, output)
