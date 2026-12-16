import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services" / "worker"))
from guest_images import STAGING_PREFIX
from worker_workspace import WorkerWorkspaceError, worker_workspace


@unittest.skipUnless(sys.platform == "linux" and os.geteuid() != 0, "Requires non-root Linux")
class WorkerWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.root = self.directory / "runtime"

    def test_restart_reaps_workspace_left_by_sigkill(self):
        ready = self.directory / "workspace-path"
        worker_code = (
            "import sys,time,tempfile\n"
            f"sys.path.insert(0, {str(Path(__file__).resolve().parents[2] / 'services' / 'worker')!r})\n"
            "from pathlib import Path\n"
            "from worker_workspace import worker_workspace\n"
            "from guest_images import STAGING_PREFIX\n"
            f"with worker_workspace(Path({str(self.root)!r})) as root:\n"
            "    workspace = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=root))\n"
            "    (workspace / 'kernel').write_bytes(b'staged image')\n"
            f"    Path({str(ready)!r}).write_text(str(workspace))\n"
            "    time.sleep(60)\n"
        )
        worker = subprocess.Popen(
            [sys.executable, "-c", worker_code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={"PATH": os.environ.get("PATH", "")},
        )
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and worker.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(ready.exists(), "Worker did not create its staging workspace.")
            stale_workspace = Path(ready.read_text())
            self.assertTrue(stale_workspace.exists())
            os.kill(worker.pid, signal.SIGKILL)
            worker.wait(timeout=5)
            self.assertTrue(stale_workspace.exists(), "SIGKILL should leave the test workspace behind.")

            with worker_workspace(self.root):
                self.assertFalse(stale_workspace.exists(), "Restart did not reap the stale workspace.")
        finally:
            if worker.poll() is None:
                os.kill(worker.pid, signal.SIGKILL)
                worker.wait(timeout=5)

    def test_active_worker_lock_prevents_reaping_live_workspace(self):
        with worker_workspace(self.root) as root:
            active_workspace = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=root))
            with self.assertRaisesRegex(WorkerWorkspaceError, "already owns"):
                with worker_workspace(self.root):
                    self.fail("A concurrent worker acquired the lock.")
            self.assertTrue(active_workspace.exists())

    def test_exit_reaps_workspace_left_by_worker_exception(self):
        with self.assertRaisesRegex(RuntimeError, "worker stopped"):
            with worker_workspace(self.root) as root:
                workspace = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=root))
                (workspace / "kernel").write_bytes(b"staged image")
                raise RuntimeError("worker stopped")

        with worker_workspace(self.root) as root:
            self.assertEqual(sorted(path.name for path in root.iterdir()), [".worker.lock"])

    def test_unexpected_symlink_is_not_followed_or_removed(self):
        target = self.directory / "outside"
        target.mkdir()
        link = self.root / f"{STAGING_PREFIX}link"
        with worker_workspace(self.root):
            pass
        link.symlink_to(target, target_is_directory=True)

        with self.assertRaisesRegex(WorkerWorkspaceError, "Unexpected object"):
            with worker_workspace(self.root):
                self.fail("Unexpected symlink was accepted.")
        self.assertTrue(target.is_dir())
        self.assertTrue(link.is_symlink())


if __name__ == "__main__":
    unittest.main()
