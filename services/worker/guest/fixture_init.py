#!/usr/local/bin/python3
"""Run only the pinned fixture patch and tests inside a disposable guest."""
import ctypes
import hashlib
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import sys
import tempfile
import time

SOURCE = Path("/usr/local/lib/formationai")
UID = 10001
EXPECTED = {
    "app.py": "ae52f45732daa655ce1af870e3b92d60eb58404b764e25eb0c1d6b29b349ef6a",
    "test_app.py": "a8a5d64d6d9edf7daad80f4b377c306a94cf3712033ede67b2fb4cf141eb0dfa",
    "preview.patch": "16cc5615a3da3c76c75e0624f527e235e01ce487c9a20373e6659ed932881e5e",
}
PATCHED = {
    "app.py": "95f66549603ef6d5f97f32f01a15ce93c9460b92e8d8b20b950ab5e157e51197",
    "test_app.py": "bc50899dff4fa5e4332e1e07696400e9fbf75979fa22d2e283cbe5894f4ebc54",
}


def _check(content, expected):
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError("Fixed fixture identity mismatch.")


def _replace_once(content, old, new):
    if content.count(old) != 1:
        raise ValueError("Fixed fixture patch context mismatch.")
    return content.replace(old, new, 1)


def _drop_privileges():
    os.setgroups([])
    os.setgid(UID)
    os.setuid(UID)
    resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))


def run_fixture():
    contents = {name: (SOURCE / name).read_bytes() for name in EXPECTED}
    contents["preview.patch"] = contents["preview.patch"].replace(b"\r\n", b"\n").rstrip(b"\n") + b"\n"
    for name, expected in EXPECTED.items():
        _check(contents[name], expected)

    app = _replace_once(
        contents["app.py"], b'    if path == "/":\n',
        b'    if path == "/health":\n        return 200, {"status": "healthy"}\n    if path == "/":\n',
    )
    tests = _replace_once(
        contents["test_app.py"], b"    def test_unknown(self):\n",
        b'    def test_health(self):\n        self.assertEqual(route("/health"), (200, {"status": "healthy"}))\n\n'
        b"    def test_unknown(self):\n",
    )
    _check(app, PATCHED["app.py"])
    _check(tests, PATCHED["test_app.py"])

    libc = ctypes.CDLL(None, use_errno=True)
    if libc.mount(b"tmpfs", b"/tmp", b"tmpfs", 6, b"size=64m,mode=1777") != 0:
        raise OSError(ctypes.get_errno(), "Cannot mount bounded guest workspace")
    os.mknod("/dev/null", stat.S_IFCHR | 0o666, os.makedev(1, 3))
    os.chmod("/dev/null", 0o666)
    with tempfile.TemporaryDirectory(prefix="fixture-", dir="/tmp") as directory:
        workspace = Path(directory)
        os.chown(workspace, UID, UID)
        (workspace / "tests").mkdir()
        (workspace / "app.py").write_bytes(app)
        (workspace / "tests" / "test_app.py").write_bytes(tests)
        process = subprocess.Popen(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            cwd=workspace, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True, preexec_fn=_drop_privileges,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "PYTHONDONTWRITEBYTECODE": "1"},
        )
        try:
            code = process.wait(timeout=45)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            return False
        return code == 0


def main():
    try:
        passed = run_fixture()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"FORMATIONAI_FIXTURE_JOB_ERROR {type(error).__name__}", flush=True)
        passed = False
    print("FORMATIONAI_FIXTURE_JOB_OK" if passed else "FORMATIONAI_FIXTURE_JOB_FAILED", flush=True)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.reboot(0x4321FEDC) != 0:
        print(f"FORMATIONAI_FIXTURE_POWEROFF_FAILED errno={ctypes.get_errno()}", flush=True)
        while True:
            time.sleep(60)


if __name__ == "__main__":
    main()
