import hashlib
import io
import json
from pathlib import Path
import sys
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services" / "runner"))
import runner


class PreviewValidationTests(unittest.TestCase):
    def setUp(self):
        patch = runner.PATCH_FILE.read_bytes().replace(b"\r\n", b"\n").rstrip(b"\n") + b"\n"
        self.preview = {
            "runId": str(uuid.uuid4()),
            "planVersion": 1,
            "planHash": "a" * 64,
            "baseCommit": runner.FIXTURE_COMMIT,
            "source": "fixture-template",
            "diff": patch.decode("utf-8"),
            "diffHash": hashlib.sha256(patch).hexdigest(),
        }

    def test_accepts_exact_pinned_preview(self):
        expected = runner.PATCH_FILE.read_bytes().replace(b"\r\n", b"\n").rstrip(b"\n") + b"\n"
        self.assertEqual(runner.load_preview(io.BytesIO(json.dumps(self.preview).encode())), expected)

    def test_rejects_modified_patch_even_with_recomputed_hash(self):
        self.preview["diff"] += "# altered\n"
        self.preview["diffHash"] = hashlib.sha256(self.preview["diff"].encode()).hexdigest()
        with self.assertRaises(runner.InvalidPreview):
            runner.load_preview(io.BytesIO(json.dumps(self.preview).encode()))

    def test_rejects_preview_with_missing_final_newline(self):
        self.preview["diff"] = self.preview["diff"].rstrip("\n")
        self.preview["diffHash"] = hashlib.sha256(self.preview["diff"].encode()).hexdigest()
        with self.assertRaises(runner.InvalidPreview):
            runner.load_preview(io.BytesIO(json.dumps(self.preview).encode()))

    def test_rejects_invalid_preview_baseline(self):
        self.preview["baseCommit"] = "0" * 40
        with self.assertRaises(runner.InvalidPreview):
            runner.load_preview(io.BytesIO(json.dumps(self.preview).encode()))

    def test_rejects_oversized_input(self):
        with self.assertRaises(runner.InvalidPreview):
            runner.load_preview(io.BytesIO(b" " * (runner.MAX_INPUT_BYTES + 1)))


if __name__ == "__main__":
    unittest.main()
