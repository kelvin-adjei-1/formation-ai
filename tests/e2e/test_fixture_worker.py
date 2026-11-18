from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services" / "worker"))
import fixture_worker
from fixture_policy import FIXTURE_COMMIT, OPERATION, PATCH_FILE
from qemu_probe import ProbeResult


class FakeApi:
    def __init__(self, claim):
        self.job = claim
        self.claims = 0
        self.beats = []
        self.completions = []

    def claim(self):
        self.claims += 1
        return self.job

    def heartbeat(self, job_id, lease):
        if self.beats:
            response = self.beats.pop(0)
            if isinstance(response, Exception):
                raise response
            return response
        return False

    def complete(self, job_id, lease, result):
        self.completions.append(result)


@unittest.skipUnless(sys.platform == "linux", "Requires Linux image staging")
class FixtureWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        directory = Path(self.temporary.name)
        self.kernel = directory / "kernel"
        self.image = directory / "image"
        self.kernel.write_bytes(b"kernel")
        self.image.write_bytes(b"initramfs")
        self.kernel_hash = hashlib.sha256(self.kernel.read_bytes()).hexdigest()
        self.image_hash = hashlib.sha256(self.image.read_bytes()).hexdigest()
        patch = PATCH_FILE.read_bytes().replace(b"\r\n", b"\n").rstrip(b"\n") + b"\n"
        self.claim = {
            "jobId": str(uuid.uuid4()),
            "runId": str(uuid.uuid4()),
            "projectId": str(uuid.uuid4()),
            "planVersion": 1,
            "planHash": "a" * 64,
            "baseCommit": FIXTURE_COMMIT,
            "artifactHash": hashlib.sha256(patch).hexdigest(),
            "patch": patch.decode(),
            "operation": OPERATION,
            "policyVersion": 1,
            "leaseToken": "b" * 64,
            "deadlineAt": (datetime.now(timezone.utc) + timedelta(seconds=90)).isoformat(),
        }
        self.api = FakeApi(self.claim)
        patcher = mock.patch.object(fixture_worker, "validate_execution_host")
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_worker(self, api=None, kernel_hash=None):
        return fixture_worker.run_one(
            api or self.api, self.kernel, kernel_hash or self.kernel_hash,
            self.image, self.image_hash,
        )

    def test_success_only_after_staged_images_are_removed(self):
        staged = []

        def fake_probe(kernel, initramfs, **kwargs):
            staged.extend((kernel, initramfs))
            return ProbeResult("exited", 0, fixture_worker.SUCCESS_MARKER + "\n")

        def complete(job_id, lease, result):
            self.assertTrue(all(not path.exists() for path in staged))
            self.api.completions.append(result)

        with mock.patch.object(fixture_worker, "run_probe", side_effect=fake_probe):
            with mock.patch.object(self.api, "complete", side_effect=complete):
                self.assertEqual(self.run_worker(), "succeeded")
        self.assertEqual(self.api.completions[0]["status"], "succeeded")

    def test_invalid_images_do_not_claim_and_bad_artifacts_do_not_execute(self):
        with self.assertRaises(ValueError):
            self.run_worker(kernel_hash="0" * 64)
        self.assertEqual(self.api.claims, 0)
        self.claim["patch"] += "changed"
        with mock.patch.object(fixture_worker, "run_probe") as probe:
            with self.assertRaisesRegex(fixture_worker.WorkerError, "artifact"):
                self.run_worker()
        probe.assert_not_called()
        self.assertEqual(self.api.completions, [])

    def test_unavailable_kvm_does_not_consume_a_job(self):
        with mock.patch.object(
            fixture_worker, "validate_execution_host",
            side_effect=fixture_worker.WorkerError("KVM unavailable"),
        ):
            with self.assertRaisesRegex(fixture_worker.WorkerError, "KVM"):
                self.run_worker()
        self.assertEqual(self.api.claims, 0)

    def test_failed_or_forged_guest_output_never_becomes_success(self):
        for result in (
            ProbeResult("timed_out", -9, fixture_worker.SUCCESS_MARKER),
            ProbeResult("exited", 1, fixture_worker.SUCCESS_MARKER),
            ProbeResult("exited", 0, fixture_worker.SUCCESS_MARKER + "\n" + fixture_worker.SUCCESS_MARKER),
            ProbeResult("exited", 0, "guest did not run fixture tests"),
        ):
            with self.subTest(result=result), mock.patch.object(fixture_worker, "run_probe", return_value=result):
                self.assertEqual(self.run_worker(), "failed")
                self.assertNotIn(result.output, json.dumps(self.api.completions[-1]))

    def test_running_cancellation_is_confirmed_before_completion(self):
        self.api.beats = [True, True]

        def fake_probe(kernel, initramfs, *, timeout, cancel):
            self.assertTrue(cancel.is_set())
            return ProbeResult("cancelled", None, "")

        with mock.patch.object(fixture_worker, "run_probe", side_effect=fake_probe):
            self.assertEqual(self.run_worker(), "cancelled")
        self.assertEqual(self.api.completions[0]["status"], "cancelled")

    def test_heartbeat_failure_stops_execution_without_completion(self):
        self.api.beats = [False, fixture_worker.WorkerError("connection lost")]

        def fake_probe(kernel, initramfs, *, timeout, cancel):
            self.assertTrue(cancel.wait(2))
            return ProbeResult("cancelled", -9, "")

        with mock.patch.object(fixture_worker, "HEARTBEAT_SECONDS", 0.01):
            with mock.patch.object(fixture_worker, "run_probe", side_effect=fake_probe):
                with self.assertRaisesRegex(fixture_worker.WorkerError, "heartbeat"):
                    self.run_worker()
        self.assertEqual(self.api.completions, [])

    def test_cancel_race_after_execution_retries_as_cancelled(self):
        self.api.beats = [False, False, True]

        def complete(job_id, lease, result):
            self.api.completions.append(result)
            if len(self.api.completions) == 1:
                raise fixture_worker.WorkerHttpError(409)

        with mock.patch.object(self.api, "complete", side_effect=complete):
            with mock.patch.object(fixture_worker, "run_probe", return_value=ProbeResult(
                "exited", 0, fixture_worker.SUCCESS_MARKER,
            )):
                self.assertEqual(self.run_worker(), "cancelled")
        self.assertEqual([item["status"] for item in self.api.completions], ["succeeded", "cancelled"])

    def test_cleanup_failure_never_reports_completion(self):
        @contextmanager
        def broken_cleanup(*args):
            yield mock.Mock(kernel=self.kernel, initramfs=self.image)
            raise OSError("cleanup failed")

        with mock.patch.object(fixture_worker, "stage_guest_images", broken_cleanup):
            with mock.patch.object(fixture_worker, "run_probe", return_value=ProbeResult(
                "exited", 0, fixture_worker.SUCCESS_MARKER,
            )):
                with self.assertRaisesRegex(OSError, "cleanup failed"):
                    self.run_worker()
        self.assertEqual(self.api.completions, [])

    def test_loopback_http_client_claims_heartbeats_and_completes(self):
        claim = self.claim
        requests = []
        token = "t" * 32

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                requests.append((self.path, self.headers, body))
                if self.path == "/internal/jobs/claim":
                    response = claim
                elif self.path.endswith("/heartbeat"):
                    response = {"jobId": claim["jobId"], "status": "running", "cancellationRequested": False}
                else:
                    response = {"jobId": claim["jobId"], "status": json.loads(body)["status"]}
                encoded = json.dumps(response).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, format, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        api = fixture_worker.WorkerApi(server.server_port, "fixture-test", token)
        with mock.patch.object(fixture_worker, "run_probe", return_value=ProbeResult(
            "exited", 0, fixture_worker.SUCCESS_MARKER,
        )):
            self.assertEqual(self.run_worker(api), "succeeded")
        self.assertEqual(len(requests), 4)
        self.assertTrue(all(headers["X-FormationAI-Worker-Token"] == token for _, headers, _ in requests))
        self.assertEqual(requests[-1][1]["X-FormationAI-Job-Lease"], claim["leaseToken"])


if __name__ == "__main__":
    unittest.main()
