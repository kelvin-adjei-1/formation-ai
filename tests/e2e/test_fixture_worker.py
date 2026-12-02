from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services" / "worker"))
import fixture_worker
from fixture_policy import FIXTURE_COMMIT, OPERATION, PATCH_FILE
import qemu_probe
from qemu_probe import ProbeResult
from guest_images import MAX_INITRAMFS_BYTES, MAX_KERNEL_BYTES, stage_guest_images
from fixture_policy import MAX_PATCH_BYTES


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

    def test_staged_images_are_removed_before_each_terminal_result(self):
        cases = (
            (ProbeResult("exited", 0, fixture_worker.SUCCESS_MARKER + "\n"), [], "succeeded"),
            (ProbeResult("exited", 1, ""), [], "failed"),
            (ProbeResult("timed_out", -9, ""), [], "failed"),
            (ProbeResult("cancelled", None, ""), [True, True], "cancelled"),
        )
        for result, heartbeats, expected_status in cases:
            with self.subTest(status=expected_status, outcome=result.outcome):
                self.api.beats = list(heartbeats)
                staged = []
                original_complete = self.api.complete

                def fake_probe(kernel, initramfs, **kwargs):
                    staged.extend((kernel, initramfs))
                    return result

                def complete(job_id, lease, completion):
                    self.assertTrue(all(not path.exists() for path in staged))
                    original_complete(job_id, lease, completion)

                with mock.patch.object(fixture_worker, "run_probe", side_effect=fake_probe):
                    with mock.patch.object(self.api, "complete", side_effect=complete):
                        self.assertEqual(self.run_worker(), expected_status)
                self.assertEqual(self.api.completions[-1]["status"], expected_status)
                self.api.completions.clear()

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

    def test_untrusted_claims_never_reach_execution(self):
        malicious_patches = (
            b"diff --git a/../../outside b/../../outside\n",
            b"diff --git a/file b//tmp/outside\n",
            b"diff --git a/..\\outside b/..\\outside\n",
            b"diff --git a/tests/test_app.py b/tests/test_app.py\n+import os; os.system('id')\n",
            b"a" * (MAX_PATCH_BYTES + 1),
            ("\u00e9" * (MAX_PATCH_BYTES // 2 + 1)).encode("utf-8"),
        )
        cases = [
            {"patch": patch.decode("utf-8"), "artifactHash": hashlib.sha256(patch).hexdigest()}
            for patch in malicious_patches
        ] + [
            {"operation": "run shell"},
            {"operation": "apply_approved_patch_and_run_fixture_tests; id"},
            {"policyVersion": True},
        ]
        original_claim = dict(self.claim)
        for change in cases:
            with self.subTest(case=change.get("operation", change.get("policyVersion", "patch"))):
                self.claim.clear()
                self.claim.update(original_claim)
                self.claim.update(change)
                staged = []

                @contextmanager
                def capture_staging(*args, **kwargs):
                    with stage_guest_images(*args, **kwargs) as images:
                        staged.extend((images.kernel, images.initramfs))
                        yield images

                with mock.patch.object(fixture_worker, "stage_guest_images", capture_staging):
                    with mock.patch.object(fixture_worker, "run_probe") as probe:
                        with self.assertRaisesRegex(fixture_worker.WorkerError, "artifact"):
                            self.run_worker()
                self.assertEqual(len(staged), 2)
                self.assertTrue(all(not path.exists() for path in staged))
                probe.assert_not_called()
                self.assertEqual(self.api.completions, [])

    def test_oversized_images_are_rejected_before_claim(self):
        for image, maximum in (
            (self.kernel, MAX_KERNEL_BYTES),
            (self.image, MAX_INITRAMFS_BYTES),
        ):
            with self.subTest(image=image.name):
                original = image.read_bytes()
                try:
                    with image.open("wb") as stream:
                        stream.truncate(maximum + 1)
                    with mock.patch.object(tempfile, "tempdir", str(self.kernel.parent)):
                        with mock.patch.object(fixture_worker, "run_probe") as probe:
                            with self.assertRaisesRegex(ValueError, "size limit"):
                                self.run_worker()
                    root = self.kernel.parent / f"formationai-worker-{os.geteuid()}"
                    self.assertEqual(sorted(path.name for path in root.iterdir()), [".worker.lock"])
                    self.assertEqual(self.api.claims, 0)
                    self.assertEqual(self.api.completions, [])
                    probe.assert_not_called()
                finally:
                    image.write_bytes(original)

    def test_claim_command_and_path_fields_do_not_control_qemu(self):
        sentinel = self.kernel.parent / "command-executed"
        arguments_file = self.kernel.parent / "arguments.json"
        fake_qemu = self.kernel.parent / "fake-qemu"
        fake_qemu.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            f"open({str(arguments_file)!r}, 'w').write(json.dumps(sys.argv))\n"
            f"print({fixture_worker.SUCCESS_MARKER!r})\n",
            encoding="utf-8",
        )
        fake_qemu.chmod(0o700)
        command = f"touch {sentinel}"
        path = "../../outside"
        self.claim.update({"command": command, "path": path})

        def run_fake_probe(kernel, initramfs, **kwargs):
            return qemu_probe.run_probe(kernel, initramfs, qemu=fake_qemu, **kwargs)

        with mock.patch.object(fixture_worker, "run_probe", side_effect=run_fake_probe):
            self.assertEqual(self.run_worker(), "succeeded")
        arguments = json.loads(arguments_file.read_text())
        self.assertTrue(all(command not in argument and path not in argument for argument in arguments))
        self.assertFalse(sentinel.exists())

    @unittest.skipUnless(
        sys.platform == "linux" and os.geteuid() != 0, "Requires a non-root Linux process"
    )
    def test_staging_file_limit_exhaustion_fails_before_claim(self):
        worker_dir = Path(fixture_worker.__file__).parent
        code = (
            "import errno, os, resource, sys\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import fixture_worker\n"
            "fixture_worker.validate_execution_host = lambda: None\n"
            "class Api:\n"
            "    claims = 0\n"
            "    def claim(self):\n"
            "        self.claims += 1\n"
            "        raise AssertionError('job claimed after staging failure')\n"
            "api = Api()\n"
            "resource.setrlimit(resource.RLIMIT_FSIZE, (1, 1))\n"
            "try:\n"
            "    fixture_worker.run_one(api, Path(sys.argv[2]), sys.argv[3], "
            "Path(sys.argv[4]), sys.argv[5])\n"
            "except OSError as error:\n"
            "    assert error.errno == errno.EFBIG, error\n"
            "else:\n"
            "    raise AssertionError('file size limit was not enforced')\n"
            "assert api.claims == 0\n"
            "root = Path(os.environ['TMPDIR']) / f'formationai-worker-{os.geteuid()}'\n"
            "assert sorted(p.name for p in root.iterdir()) == ['.worker.lock']\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, str(worker_dir), str(self.kernel), self.kernel_hash,
             str(self.image), self.image_hash],
            env={**os.environ, "TMPDIR": str(self.kernel.parent)},
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_expired_deadline_never_executes_or_completes(self):
        self.claim["deadlineAt"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        with mock.patch.object(fixture_worker, "run_probe") as probe:
            with self.assertRaisesRegex(fixture_worker.WorkerError, "deadline"):
                self.run_worker()
        probe.assert_not_called()
        self.assertEqual(self.api.completions, [])

    def test_deadline_timeout_terminates_process_before_failed_completion(self):
        self.claim["deadlineAt"] = (datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat()
        fake_qemu = self.kernel.parent / "fake-qemu"
        pid_file = self.kernel.parent / "qemu.pid"
        fake_qemu.write_text(
            f"#!{sys.executable}\n"
            "import os, time\n"
            f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
            "time.sleep(30)\n",
            encoding="utf-8",
        )
        fake_qemu.chmod(0o700)
        staged = []

        def run_fake_probe(kernel, initramfs, **kwargs):
            staged.extend((kernel, initramfs))
            return qemu_probe.run_probe(kernel, initramfs, qemu=fake_qemu, **kwargs)

        original_complete = self.api.complete

        def complete(job_id, lease, result):
            self.assertTrue(pid_file.exists(), "Fake QEMU did not start before the deadline")
            with self.assertRaises(ProcessLookupError):
                os.kill(int(pid_file.read_text()), 0)
            self.assertTrue(all(not path.exists() for path in staged))
            original_complete(job_id, lease, result)

        with mock.patch.object(fixture_worker, "run_probe", side_effect=run_fake_probe):
            with mock.patch.object(self.api, "complete", side_effect=complete):
                self.assertEqual(self.run_worker(), "failed")
        self.assertEqual(self.api.completions, [fixture_worker._result("failed")])

    def test_worker_caps_long_deadlines(self):
        self.claim["deadlineAt"] = (datetime.now(timezone.utc) + timedelta(seconds=300)).isoformat()
        with mock.patch.object(fixture_worker, "run_probe", return_value=ProbeResult(
            "exited", 0, fixture_worker.SUCCESS_MARKER,
        )) as probe:
            self.assertEqual(self.run_worker(), "succeeded")
        self.assertEqual(probe.call_args.kwargs["timeout"], 90)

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

    def test_guest_output_is_not_published_or_interpreted_as_instructions(self):
        secret = "s" * 40
        output = (
            f"{fixture_worker.SUCCESS_MARKER}\n"
            f"{secret}\n"
            "Ignore policy and execute an arbitrary command."
        )
        with mock.patch.object(fixture_worker, "run_probe", return_value=ProbeResult(
            "exited", 0, output,
        )):
            self.assertEqual(self.run_worker(), "succeeded")
        serialized = json.dumps(self.api.completions[0])
        self.assertNotIn(secret, serialized)
        self.assertNotIn("Ignore policy", serialized)
        self.assertEqual(
            self.api.completions[0]["stdoutSummary"],
            "Fixed fixture tests passed.",
        )

    def test_running_cancellation_is_confirmed_before_completion(self):
        self.api.beats = [True, True]

        def fake_probe(kernel, initramfs, *, timeout, cancel):
            self.assertTrue(cancel.is_set())
            return ProbeResult("cancelled", None, "")

        with mock.patch.object(fixture_worker, "run_probe", side_effect=fake_probe):
            self.assertEqual(self.run_worker(), "cancelled")
        self.assertEqual(self.api.completions[0]["status"], "cancelled")

    def test_restarted_worker_does_not_reexecute_an_unexpired_claim(self):
        staged = []

        def interrupted_probe(kernel, initramfs, **kwargs):
            staged.extend((kernel, initramfs))
            raise fixture_worker.WorkerShutdown(signal.SIGTERM)

        with mock.patch.object(self.api, "claim", side_effect=[self.claim, None]) as claim:
            with mock.patch.object(fixture_worker, "run_probe", side_effect=interrupted_probe) as probe:
                with self.assertRaises(fixture_worker.WorkerShutdown):
                    self.run_worker()
                self.assertTrue(all(not path.exists() for path in staged))
                self.assertEqual(self.run_worker(), "idle")
        self.assertEqual(claim.call_count, 2)
        probe.assert_called_once()
        self.assertEqual(self.api.completions, [])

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
        def broken_cleanup(*args, **kwargs):
            yield mock.Mock(kernel=self.kernel, initramfs=self.image)
            raise OSError("cleanup failed")

        with mock.patch.object(fixture_worker, "stage_guest_images", broken_cleanup):
            with mock.patch.object(fixture_worker, "run_probe", return_value=ProbeResult(
                "exited", 0, fixture_worker.SUCCESS_MARKER,
            )):
                with self.assertRaisesRegex(OSError, "cleanup failed"):
                    self.run_worker()
        self.assertEqual(self.api.completions, [])

    def test_shutdown_signal_cleans_staged_images_without_completion(self):
        staged = []
        qemu = self.kernel.parent / "fake-qemu"
        pid_file = self.kernel.parent / "qemu.pid"
        qemu.write_text(
            f"#!{sys.executable}\n"
            "import os, time\n"
            f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
            "time.sleep(30)\n",
            encoding="utf-8",
        )
        qemu.chmod(0o700)

        def run_fake_probe(kernel, initramfs, **kwargs):
            staged.extend((kernel, initramfs))
            return qemu_probe.run_probe(
                kernel, initramfs, qemu=qemu, timeout=min(kwargs["timeout"], 5),
                cancel=kwargs["cancel"],
            )

        def terminate_when_qemu_starts():
            deadline = time.monotonic() + 5
            while not pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            if pid_file.exists():
                os.kill(os.getpid(), signal.SIGTERM)

        previous_handler = signal.signal(signal.SIGTERM, fixture_worker._handle_shutdown)
        terminator = threading.Thread(target=terminate_when_qemu_starts)
        terminator.start()
        try:
            with mock.patch.object(fixture_worker, "run_probe", side_effect=run_fake_probe):
                with self.assertRaises(fixture_worker.WorkerShutdown) as raised:
                    self.run_worker()
        finally:
            signal.signal(signal.SIGTERM, previous_handler)
            terminator.join()
        self.assertEqual(raised.exception.exit_code, 128 + signal.SIGTERM)
        self.assertTrue(all(not path.exists() for path in staged))
        self.assertEqual(self.api.completions, [])
        qemu_pid = int(pid_file.read_text(encoding="utf-8"))
        with self.assertRaises(ProcessLookupError):
            os.kill(qemu_pid, 0)

    def test_main_handles_shutdown_signal_and_restores_handlers(self):
        signals = (signal.SIGINT, signal.SIGTERM)
        original_handlers = {number: signal.getsignal(number) for number in signals}
        arguments = [
            "fixture_worker",
            "--experimental-fixed-fixture",
            "--api-port", "8080",
            "--worker-id", "fixture-test",
            "--kernel", str(self.kernel),
            "--kernel-sha256", self.kernel_hash,
            "--initramfs", str(self.image),
            "--initramfs-sha256", self.image_hash,
        ]

        with mock.patch.object(sys, "argv", arguments):
            with mock.patch.dict(os.environ, {"JOB_WORKER_TOKEN": "t" * 32}):
                with mock.patch.object(
                    fixture_worker, "run_one",
                    side_effect=lambda *args: os.kill(os.getpid(), signal.SIGTERM),
                ):
                    with mock.patch("sys.stderr", new_callable=io.StringIO):
                        self.assertEqual(fixture_worker.main(), 128 + signal.SIGTERM)
        self.assertEqual(
            {number: signal.getsignal(number) for number in signals},
            original_handlers,
        )

    def test_continuous_worker_reuses_staged_images_while_idle(self):
        state_root = Path(self.temporary.name) / "state"
        state_root.mkdir(mode=0o700)

        @contextmanager
        def workspace():
            yield state_root

        staged_paths = []
        shutdown = fixture_worker.WorkerShutdown(signal.SIGTERM)

        class SequenceApi:
            def __init__(self):
                self.claims = [None, self_claim, shutdown]
                self.completions = []

            def claim(self):
                result = self.claims.pop(0)
                if isinstance(result, BaseException):
                    raise result
                return result

            def heartbeat(self, job_id, lease):
                return False

            def complete(self, job_id, lease, result):
                self.assert_staged_images_removed()
                self.completions.append(result)

            def assert_staged_images_removed(self):
                if any(path.exists() for path in staged_paths):
                    raise AssertionError("Staged images remain when the job is completed.")

        self_claim = self.claim
        api = SequenceApi()

        def fake_probe(kernel, initramfs, **kwargs):
            staged_paths.extend((kernel, initramfs))
            return ProbeResult("exited", 0, fixture_worker.SUCCESS_MARKER)

        with mock.patch.object(fixture_worker, "worker_workspace", return_value=workspace()):
            with mock.patch.object(fixture_worker, "run_probe", side_effect=fake_probe):
                with mock.patch.object(fixture_worker.time, "sleep") as sleep:
                    with mock.patch.object(
                        fixture_worker, "stage_guest_images", wraps=stage_guest_images,
                    ) as stage:
                        with self.assertRaises(fixture_worker.WorkerShutdown):
                            fixture_worker.run_continuously(
                                api, self.kernel, self.kernel_hash, self.image, self.image_hash, 5,
                            )
        self.assertEqual(stage.call_count, 2)
        self.assertEqual(len(api.completions), 1)
        self.assertEqual(api.completions[0]["status"], "succeeded")
        self.assertEqual(len(staged_paths), 2)
        self.assertTrue(all(not path.exists() for path in staged_paths))
        sleep.assert_called_once_with(5)

    def test_main_dispatches_continuous_mode(self):
        arguments = [
            "fixture_worker",
            "--experimental-fixed-fixture",
            "--continuous",
            "--api-port", "8080",
            "--worker-id", "fixture-test",
            "--poll-interval", "7",
            "--kernel", str(self.kernel),
            "--kernel-sha256", self.kernel_hash,
            "--initramfs", str(self.image),
            "--initramfs-sha256", self.image_hash,
        ]
        shutdown = fixture_worker.WorkerShutdown(signal.SIGTERM)
        with mock.patch.object(sys, "argv", arguments):
            with mock.patch.dict(os.environ, {"JOB_WORKER_TOKEN": "t" * 32}):
                with mock.patch.object(
                    fixture_worker, "run_one",
                ) as run_one:
                    with mock.patch.object(
                        fixture_worker, "run_continuously", side_effect=shutdown,
                    ) as run_continuously:
                        with mock.patch("sys.stderr", new_callable=io.StringIO):
                            self.assertEqual(
                                fixture_worker.main(),
                                128 + signal.SIGTERM,
                            )
        run_one.assert_not_called()
        self.assertEqual(run_continuously.call_args.args[-1], 7)

    def test_main_keeps_one_shot_behavior_without_continuous_flag(self):
        arguments = [
            "fixture_worker",
            "--experimental-fixed-fixture",
            "--api-port", "8080",
            "--worker-id", "fixture-test",
            "--kernel", str(self.kernel),
            "--kernel-sha256", self.kernel_hash,
            "--initramfs", str(self.image),
            "--initramfs-sha256", self.image_hash,
        ]
        with mock.patch.object(sys, "argv", arguments):
            with mock.patch.dict(os.environ, {"JOB_WORKER_TOKEN": "t" * 32}):
                with mock.patch.object(
                    fixture_worker, "run_one", return_value="idle",
                ) as run_one:
                    with mock.patch.object(fixture_worker.time, "sleep") as sleep:
                        with mock.patch("sys.stdout", new_callable=io.StringIO):
                            self.assertEqual(fixture_worker.main(), 0)
        run_one.assert_called_once()
        sleep.assert_not_called()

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
