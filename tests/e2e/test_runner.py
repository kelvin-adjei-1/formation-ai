import hashlib
import io
import json
from pathlib import Path
import sys
import tracemalloc
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services" / "runner"))
import runner
import fixture_policy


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


class ClaimArtifactPreflightTests(unittest.TestCase):
    def setUp(self):
        self.patch = fixture_policy.PATCH_FILE.read_bytes().replace(b"\r\n", b"\n").rstrip(b"\n") + b"\n"
        self.claim = {
            "operation": fixture_policy.OPERATION,
            "policyVersion": fixture_policy.POLICY_VERSION,
            "baseCommit": fixture_policy.FIXTURE_COMMIT,
            "artifactHash": hashlib.sha256(self.patch).hexdigest(),
            "patch": self.patch.decode("utf-8"),
        }

    def test_accepts_exact_claim_artifact(self):
        self.assertEqual(fixture_policy.validate_claim_artifact(self.claim), self.patch)

    def test_rejects_malformed_or_incomplete_claim(self):
        for claim in (None, [], {}):
            with self.subTest(claim=claim):
                with self.assertRaises(fixture_policy.InvalidArtifact):
                    fixture_policy.validate_claim_artifact(claim)

    def test_rejects_unsupported_operation_and_policy(self):
        for field, value in (("operation", "run shell"), ("policyVersion", 2), ("policyVersion", True)):
            with self.subTest(field=field, value=value):
                with self.assertRaises(fixture_policy.InvalidArtifact):
                    fixture_policy.validate_claim_artifact({**self.claim, field: value})

    def test_rejects_changed_identity_and_content(self):
        altered = self.patch + b"# altered\n"
        traversal = b"diff --git a/../../outside b/../../outside\n"
        cases = (
            {"baseCommit": "0" * 40},
            {"artifactHash": "0" * 64},
            {"artifactHash": self.claim["artifactHash"].upper()},
            {"patch": altered.decode(), "artifactHash": hashlib.sha256(altered).hexdigest()},
            {"patch": traversal.decode(), "artifactHash": hashlib.sha256(traversal).hexdigest()},
        )
        for change in cases:
            with self.subTest(change=change):
                with self.assertRaises(fixture_policy.InvalidArtifact):
                    fixture_policy.validate_claim_artifact({**self.claim, **change})

    def test_rejects_oversized_or_invalid_patch(self):
        for patch in ("a" * (fixture_policy.MAX_PATCH_BYTES + 1), "\u00e9" * 32769):
            with self.subTest(length=len(patch)):
                with self.assertRaisesRegex(fixture_policy.InvalidArtifact, "exceeds the size limit"):
                    fixture_policy.validate_claim_artifact({**self.claim, "patch": patch})
        for patch in ("\ud800", None):
            with self.assertRaises(fixture_policy.InvalidArtifact):
                fixture_policy.validate_claim_artifact({**self.claim, "patch": patch})

        boundary = b"a" * fixture_policy.MAX_PATCH_BYTES
        with self.assertRaisesRegex(fixture_policy.InvalidArtifact, "exact pinned fixture patch"):
            fixture_policy.validate_claim_artifact({
                **self.claim, "patch": boundary.decode(),
                "artifactHash": hashlib.sha256(boundary).hexdigest(),
            })


class RunnerOutputTests(unittest.TestCase):
    def test_command_receives_input_while_capturing_output(self):
        payload = b"fixture input"
        output = runner.run_command([
            sys.executable, "-c",
            "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())",
        ], input_bytes=payload)
        self.assertEqual(output, payload.decode())

    def test_large_output_is_actively_bounded_and_keeps_tail(self):
        tracemalloc.start()
        try:
            output = runner.run_command([
                sys.executable, "-c",
                "import sys; chunk=b'x'*65536; "
                "[(sys.stdout.buffer.write(chunk)) for _ in range(512)]; "
                "sys.stdout.buffer.write(b'END')",
            ])
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(len(output.encode("utf-8")), runner.MAX_OUTPUT_BYTES)
        self.assertTrue(output.endswith("END"))
        self.assertLess(peak, 2 * 1024 * 1024)

    def test_invalid_utf8_summary_remains_bounded(self):
        output = runner.run_command([
            sys.executable, "-c",
            f"import sys; sys.stdout.buffer.write(b'\\xff'*{runner.MAX_OUTPUT_BYTES})",
        ])
        self.assertLessEqual(len(output.encode("utf-8")), runner.MAX_OUTPUT_BYTES)
        self.assertTrue(output)

    def test_timeout_and_failure_preserve_bounded_output(self):
        with self.assertRaisesRegex(RuntimeError, "Command timed out") as timed_out:
            runner.run_command([
                sys.executable, "-c",
                "import sys,time; print('started', flush=True); time.sleep(30)",
            ], timeout=2)
        self.assertIn("started", str(timed_out.exception))
        with self.assertRaisesRegex(RuntimeError, "Command failed") as failed:
            runner.run_command([
                sys.executable, "-c",
                "import sys; print('error', file=sys.stderr); sys.exit(3)",
            ])
        self.assertIn("error", str(failed.exception))


if __name__ == "__main__":
    unittest.main()
