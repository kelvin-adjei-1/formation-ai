import hashlib
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services" / "worker"))
import qemu_probe
import guest_images


@unittest.skipUnless(sys.platform == "linux" and os.geteuid() != 0, "Requires non-root Linux")
class QemuProbeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        directory = Path(self.temporary.name)
        self.kernel = directory / "kernel"
        self.initramfs = directory / "initramfs"
        self.kernel.touch()
        self.initramfs.touch()
        self.qemu = directory / "fake-qemu"

    def fake_qemu(self, body):
        self.qemu.write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
        self.qemu.chmod(0o700)

    def probe(self, **kwargs):
        return qemu_probe.run_probe(self.kernel, self.initramfs, qemu=self.qemu, **kwargs)

    def test_runs_without_network_or_inherited_credentials(self):
        self.fake_qemu(
            "import os,sys\n"
            "assert sys.argv[sys.argv.index('-nic')+1] == 'none'\n"
            "assert sys.argv[sys.argv.index('-machine')+1] == 'q35,accel=kvm'\n"
            "assert '-nodefaults' in sys.argv and '-monitor' in sys.argv\n"
            "assert not set(sys.argv) & {'-netdev', '-device', '-drive', '-blockdev', '-hda'}\n"
            "assert 'FORMATIONAI_PROBE_SECRET' not in os.environ\n"
            "assert 'JOB_WORKER_TOKEN' not in os.environ\n"
            "assert os.getcwd() == '/'\n"
            "print('trusted guest output')"
        )
        with mock.patch.dict(os.environ, {
            "FORMATIONAI_PROBE_SECRET": "not-a-real-secret",
            "JOB_WORKER_TOKEN": "not-a-real-token",
        }):
            result = self.probe()
        self.assertEqual((result.outcome, result.exit_code), ("exited", 0))
        self.assertIn("trusted guest output", result.output)

    def test_bounds_serial_output_and_invalid_utf8(self):
        self.fake_qemu("import sys\nsys.stdout.buffer.write(b'\\xff' * 65536)")
        result = self.probe()
        self.assertEqual(result.exit_code, 0)
        self.assertTrue(result.output)
        self.assertLessEqual(len(result.output.encode("utf-8")), qemu_probe.MAX_OUTPUT_BYTES)

    def test_timeout_and_cancellation_stop_qemu(self):
        self.fake_qemu("import time\nprint('started', flush=True)\ntime.sleep(30)")
        timed_out = self.probe(timeout=0.5)
        self.assertEqual(timed_out.outcome, "timed_out")
        self.assertLess(timed_out.exit_code, 0)
        self.assertIn("started", timed_out.output)

        cancel = threading.Event()
        timer = threading.Timer(0.5, cancel.set)
        timer.start()
        try:
            cancelled = self.probe(cancel=cancel)
        finally:
            timer.cancel()
        self.assertEqual(cancelled.outcome, "cancelled")
        self.assertLess(cancelled.exit_code, 0)
        self.assertIn("started", cancelled.output)

    def test_pre_cancelled_does_not_start_and_root_is_rejected(self):
        self.fake_qemu("raise SystemExit(42)")
        cancel = threading.Event()
        cancel.set()
        self.assertEqual(self.probe(cancel=cancel).outcome, "cancelled")
        with mock.patch.object(qemu_probe.os, "geteuid", return_value=0):
            with self.assertRaisesRegex(RuntimeError, "non-root"):
                self.probe()

    def test_timeout_kills_descendant_in_process_group(self):
        self.fake_qemu(
            "import subprocess,sys,time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            "print(child.pid, flush=True)\n"
            "time.sleep(30)"
        )
        result = self.probe(timeout=0.5)
        self.assertEqual(result.outcome, "timed_out")
        child_stat = Path("/proc") / result.output.strip() / "stat"
        for _ in range(100):
            try:
                state = child_stat.read_text().rsplit(") ", 1)[1][0]
            except FileNotFoundError:
                break
            if state == "Z":
                break
            time.sleep(0.01)
        else:
            self.fail("Descendant was still running after probe timeout")

    def test_worker_death_kills_qemu(self):
        pid_file = self.kernel.parent / "qemu.pid"
        self.fake_qemu(
            "import os,time\n"
            f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
            "time.sleep(30)"
        )
        worker_code = (
            "import sys\n"
            f"sys.path.insert(0, {str(Path(__file__).resolve().parents[2] / 'services' / 'worker')!r})\n"
            "from pathlib import Path\n"
            "import qemu_probe\n"
            f"qemu_probe.run_probe(Path({str(self.kernel)!r}), Path({str(self.initramfs)!r}), "
            f"qemu=Path({str(self.qemu)!r}), timeout=120)\n"
        )
        worker = subprocess.Popen(
            [sys.executable, "-c", worker_code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/bin"},
            start_new_session=True,
        )
        qemu_pid = None
        try:
            deadline = time.monotonic() + 5
            while not pid_file.exists() and worker.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(pid_file.exists(), "QEMU did not start.")
            qemu_pid = int(pid_file.read_text())
            os.kill(worker.pid, signal.SIGKILL)
            worker.wait(timeout=5)

            for _ in range(200):
                try:
                    state = (Path("/proc") / str(qemu_pid) / "stat").read_text().rsplit(") ", 1)[1][0]
                except FileNotFoundError:
                    break
                if state == "Z":
                    break
                time.sleep(0.01)
            else:
                self.fail("QEMU was still running after its worker was killed.")
        finally:
            if worker.poll() is None:
                os.kill(worker.pid, signal.SIGKILL)
                worker.wait(timeout=5)
            if qemu_pid is not None:
                try:
                    os.kill(qemu_pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def test_failure_and_invalid_timeout_are_reported(self):
        self.fake_qemu("raise SystemExit(7)")
        result = self.probe()
        self.assertEqual((result.outcome, result.exit_code), ("exited", 7))
        with self.assertRaises(ValueError):
            self.probe(timeout=121)

    def test_probe_accepts_verified_snapshots_not_mutated_sources(self):
        self.kernel.write_bytes(b"kernel snapshot")
        self.initramfs.write_bytes(b"initramfs snapshot")
        self.fake_qemu(
            "from pathlib import Path\n"
            "import sys\n"
            "assert Path(sys.argv[sys.argv.index('-kernel')+1]).read_bytes() == b'kernel snapshot'\n"
            "assert Path(sys.argv[sys.argv.index('-initrd')+1]).read_bytes() == b'initramfs snapshot'"
        )
        kernel_hash = hashlib.sha256(self.kernel.read_bytes()).hexdigest()
        initramfs_hash = hashlib.sha256(self.initramfs.read_bytes()).hexdigest()
        with guest_images.stage_guest_images(
            self.kernel, kernel_hash, self.initramfs, initramfs_hash,
        ) as images:
            self.kernel.write_bytes(b"changed")
            self.initramfs.write_bytes(b"changed")
            result = qemu_probe.run_probe(images.kernel, images.initramfs, qemu=self.qemu)
        self.assertEqual((result.outcome, result.exit_code), ("exited", 0))
        self.assertFalse(images.kernel.exists())


if __name__ == "__main__":
    unittest.main()
