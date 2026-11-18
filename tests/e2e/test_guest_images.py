import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services" / "worker"))
import guest_images


@unittest.skipUnless(sys.platform == "linux", "Requires Linux file-open semantics")
class GuestImageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.kernel = self.directory / "kernel"
        self.initramfs = self.directory / "initramfs"
        self.kernel.write_bytes(b"trusted kernel")
        self.initramfs.write_bytes(b"trusted initramfs")
        self.kernel_hash = hashlib.sha256(self.kernel.read_bytes()).hexdigest()
        self.initramfs_hash = hashlib.sha256(self.initramfs.read_bytes()).hexdigest()
        patcher = mock.patch.object(guest_images.tempfile, "tempdir", str(self.directory))
        patcher.start()
        self.addCleanup(patcher.stop)

    def stage(self, **overrides):
        arguments = {
            "kernel": self.kernel,
            "kernel_sha256": self.kernel_hash,
            "initramfs": self.initramfs,
            "initramfs_sha256": self.initramfs_hash,
        }
        return guest_images.stage_guest_images(**{**arguments, **overrides})

    def assert_no_staging_directories(self):
        self.assertEqual(list(self.directory.glob("formationai-guest-*")), [])

    def test_pinned_images_are_snapshotted_and_cleaned(self):
        with self.stage() as images:
            self.assertEqual(images.kernel.read_bytes(), b"trusted kernel")
            self.assertEqual(images.initramfs.read_bytes(), b"trusted initramfs")
            self.assertEqual(images.kernel.stat().st_mode & 0o777, 0o400)
            self.kernel.write_bytes(b"changed after staging")
            self.assertEqual(images.kernel.read_bytes(), b"trusted kernel")
        self.assertFalse(images.kernel.exists())
        self.assert_no_staging_directories()

    def test_hash_failure_and_exception_clean_up(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            with self.stage(initramfs_sha256="0" * 64):
                self.fail("Mismatched image was accepted")
        self.assert_no_staging_directories()
        with self.assertRaisesRegex(RuntimeError, "caller failed"):
            with self.stage():
                raise RuntimeError("caller failed")
        self.assert_no_staging_directories()

    def test_rejects_malformed_hash_relative_path_and_oversized_file(self):
        for overrides in (
            {"kernel_sha256": self.kernel_hash.upper()},
            {"kernel_sha256": "bad"},
            {"kernel": Path("relative")},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    with self.stage(**overrides):
                        self.fail("Invalid image was accepted")
        with mock.patch.object(guest_images, "MAX_KERNEL_BYTES", 4):
            with self.assertRaisesRegex(ValueError, "size limit"):
                with self.stage():
                    self.fail("Oversized image was accepted")
        self.assert_no_staging_directories()

    def test_rejects_symlink_and_fifo_without_blocking(self):
        symlink = self.directory / "link"
        symlink.symlink_to(self.kernel)
        with self.assertRaises(OSError):
            with self.stage(kernel=symlink):
                self.fail("Symlink was accepted")
        fifo = self.directory / "fifo"
        os.mkfifo(fifo)
        with self.assertRaisesRegex(ValueError, "regular file"):
            with self.stage(kernel=fifo):
                self.fail("FIFO was accepted")
        self.assert_no_staging_directories()


if __name__ == "__main__":
    unittest.main()
