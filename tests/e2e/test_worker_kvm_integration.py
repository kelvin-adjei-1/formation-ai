"""Exercise one fixed-fixture worker job against a local mock API and real KVM."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sys
import threading
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services" / "worker"))
import fixture_worker
from fixture_policy import FIXTURE_COMMIT, OPERATION, PATCH_FILE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", required=True, type=Path)
    parser.add_argument("--kernel-sha256", required=True)
    parser.add_argument("--initramfs", required=True, type=Path)
    parser.add_argument("--initramfs-sha256", required=True)
    parser.add_argument("--expect-failure", action="store_true")
    args = parser.parse_args()

    token = secrets.token_hex(32)
    lease = secrets.token_hex(32)
    patch = PATCH_FILE.read_bytes().replace(b"\r\n", b"\n").rstrip(b"\n") + b"\n"
    claim = {
        "jobId": str(uuid.uuid4()),
        "runId": str(uuid.uuid4()),
        "projectId": str(uuid.uuid4()),
        "planVersion": 1,
        "planHash": "a" * 64,
        "baseCommit": FIXTURE_COMMIT,
        "artifactHash": hashlib.sha256(patch).hexdigest(),
        "patch": patch.decode("utf-8"),
        "operation": OPERATION,
        "policyVersion": 1,
        "leaseToken": lease,
        "deadlineAt": (datetime.now(timezone.utc) + timedelta(seconds=110)).isoformat(),
    }
    completed = []
    beats = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if (
                self.headers.get("X-FormationAI-Worker-Token") != token
                or self.headers.get("X-FormationAI-Worker-Id") != "kvm-fixture-test"
            ):
                self.send_error(401)
                return
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.path == "/internal/jobs/claim":
                response = claim
            elif self.headers.get("X-FormationAI-Job-Lease") != lease:
                self.send_error(401)
                return
            elif self.path == f"/internal/jobs/{claim['jobId']}/heartbeat":
                beats.append(True)
                response = {"jobId": claim["jobId"], "status": "running", "cancellationRequested": False}
            elif self.path == f"/internal/jobs/{claim['jobId']}/complete":
                completion = json.loads(body)
                completed.append(completion)
                response = {"jobId": claim["jobId"], "status": completion["status"]}
            else:
                self.send_error(404)
                return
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
    try:
        api = fixture_worker.WorkerApi(server.server_port, "kvm-fixture-test", token)
        status = fixture_worker.run_one(
            api, args.kernel, args.kernel_sha256, args.initramfs, args.initramfs_sha256,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    expected_status = "failed" if args.expect_failure else "succeeded"
    expected_result = {
        "status": expected_status, "exitCode": 1 if args.expect_failure else 0,
        "stdoutSummary": "" if args.expect_failure else "Fixed fixture tests passed.",
        "stderrSummary": "Fixed fixture execution failed." if args.expect_failure else "",
    }
    if status != expected_status or len(beats) < 2 or completed != [expected_result]:
        raise RuntimeError(f"Fixed-fixture KVM integration failed: status={status}, completions={completed}")
    print(f"PASS: mock API claim, fixed-fixture KVM run, and {expected_status} completion.")


if __name__ == "__main__":
    main()
