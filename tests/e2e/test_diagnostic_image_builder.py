import gzip
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build-diagnostic-initramfs.sh"


@unittest.skipUnless(sys.platform == "linux" and os.geteuid() != 0, "Requires non-root Linux")
class DiagnosticImageBuilderTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        root = self.directory / "root"
        for directory in ("etc", "usr/local/bin", "usr/local/lib", "usr/lib/x86_64-linux-gnu", "usr/lib64"):
            (root / directory).mkdir(parents=True, exist_ok=True)
        (root / "init").write_bytes(b"diagnostic init\n")
        (root / "usr/local/bin/python3").write_bytes(b"fixture python\n")
        (root / "usr/local/lib/runtime").write_bytes(b"fixture runtime\n")
        (root / "usr/lib/x86_64-linux-gnu/libc.so").write_bytes(b"fixture library\n")
        (root / "lib").symlink_to("usr/lib")
        (root / "lib64").symlink_to("usr/lib64")
        self.tar = self.directory / "rootfs.tar"
        with tarfile.open(self.tar, "w") as archive:
            archive.add(root, arcname=".")

    def build(self, source, output):
        return subprocess.run(
            ["sh", str(SCRIPT), str(source), str(output)],
            capture_output=True, text=True, timeout=30,
        )

    def test_build_is_repeatable_and_contains_the_runtime(self):
        first = self.directory / "first.gz"
        second = self.directory / "second.gz"
        for output in (first, second):
            result = self.build(self.tar, output)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        archive = gzip.decompress(first.read_bytes())
        listing = subprocess.run(
            ["cpio", "-it", "--quiet"], input=archive, capture_output=True, check=True,
        ).stdout.decode().splitlines()
        self.assertIn("init", listing)
        self.assertIn("usr/local/bin/python3", listing)
        self.assertIn("usr/lib/x86_64-linux-gnu/libc.so", listing)
        self.assertNotIn("rootfs.tar", listing)

    def test_rejects_existing_output_and_invalid_source(self):
        output = self.directory / "existing.gz"
        output.write_bytes(b"do not replace")
        result = self.build(self.tar, output)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(output.read_bytes(), b"do not replace")
        result = self.build(self.directory / "missing.tar", self.directory / "new.gz")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.directory / "new.gz").exists())


if __name__ == "__main__":
    unittest.main()
