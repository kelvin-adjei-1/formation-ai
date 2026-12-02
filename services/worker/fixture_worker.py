"""Experimental supervisor for the exact fixed fixture only."""
import argparse
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import re
import signal
import stat
import sys
import threading
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runner"))
from fixture_policy import InvalidArtifact, validate_claim_artifact
from guest_images import stage_guest_images
from qemu_probe import run_probe
from worker_workspace import WorkerWorkspaceError, worker_workspace

MAX_RESPONSE_BYTES = 128 * 1024
HEARTBEAT_SECONDS = 5
SUCCESS_MARKER = "FORMATIONAI_FIXTURE_JOB_OK"


class WorkerError(RuntimeError):
    pass


class WorkerHttpError(WorkerError):
    def __init__(self, status):
        super().__init__(f"Worker API returned HTTP {status}.")
        self.status = status


class WorkerShutdown(WorkerError):
    def __init__(self, signal_number):
        super().__init__(f"Worker received shutdown signal {signal_number}.")
        self.exit_code = 128 + signal_number


def _handle_shutdown(signal_number, _frame):
    raise WorkerShutdown(signal_number)


class WorkerApi:
    def __init__(self, port, worker_id, token):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Worker API port is invalid.")
        if not isinstance(worker_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", worker_id):
            raise ValueError("Worker ID is invalid.")
        if (
            not isinstance(token, str) or len(token) < 32
            or any(not 0x21 <= ord(character) <= 0x7e for character in token)
        ):
            raise ValueError("Worker token is invalid.")
        self._port = port
        self._headers = {
            "X-FormationAI-Worker-Id": worker_id,
            "X-FormationAI-Worker-Token": token,
            "Content-Type": "application/json",
        }

    def _post(self, path, *, lease=None, body=None):
        headers = dict(self._headers)
        if lease is not None:
            headers["X-FormationAI-Job-Lease"] = lease
        payload = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
        connection = http.client.HTTPConnection("127.0.0.1", self._port, timeout=5)
        try:
            connection.request("POST", path, body=payload, headers=headers)
            response = connection.getresponse()
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise WorkerError("Worker API response exceeds the size limit.")
            if response.status == 204:
                return None
            if response.status != 200:
                raise WorkerHttpError(response.status)
            try:
                data = json.loads(raw)
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise WorkerError("Worker API returned invalid JSON.") from error
            if not isinstance(data, dict):
                raise WorkerError("Worker API returned an invalid response.")
            return data
        except (OSError, http.client.HTTPException) as error:
            raise WorkerError("Worker API communication failed.") from error
        finally:
            connection.close()

    def claim(self):
        return self._post("/internal/jobs/claim")

    def heartbeat(self, job_id, lease):
        result = self._post(f"/internal/jobs/{job_id}/heartbeat", lease=lease)
        if (
            result is None or result.get("jobId") != job_id
            or result.get("status") != "running"
            or type(result.get("cancellationRequested")) is not bool
        ):
            raise WorkerError("Worker API returned an invalid heartbeat.")
        return result["cancellationRequested"]

    def complete(self, job_id, lease, result):
        response = self._post(f"/internal/jobs/{job_id}/complete", lease=lease, body=result)
        if response is None or response.get("jobId") != job_id or response.get("status") != result["status"]:
            raise WorkerError("Worker API returned an invalid completion.")


def _claim_identity(claim):
    if not isinstance(claim, dict):
        raise WorkerError("Worker API returned an invalid claim.")
    try:
        job_id = str(uuid.UUID(claim["jobId"]))
        for field in ("runId", "projectId"):
            uuid.UUID(claim[field])
        deadline = datetime.fromisoformat(claim["deadlineAt"].replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise WorkerError("Worker API returned an invalid claim identity.") from error
    if (
        job_id != claim["jobId"] or deadline.tzinfo is None
        or type(claim.get("planVersion")) is not int or claim["planVersion"] < 1
        or not isinstance(claim.get("planHash"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", claim["planHash"])
        or not isinstance(claim.get("leaseToken"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", claim["leaseToken"])
    ):
        raise WorkerError("Worker API returned an invalid claim identity.")
    return job_id, claim["leaseToken"], deadline


def _result(status):
    return {
        "status": status,
        "exitCode": 0 if status == "succeeded" else (None if status == "cancelled" else 1),
        "stdoutSummary": "Fixed fixture tests passed." if status == "succeeded" else "",
        "stderrSummary": "Fixed fixture execution failed." if status == "failed" else "",
    }


def validate_execution_host():
    if sys.platform != "linux" or os.geteuid() == 0:
        raise WorkerError("The fixture worker requires a non-root Linux account.")
    try:
        device = os.stat("/dev/kvm")
    except OSError as error:
        raise WorkerError("The KVM device is unavailable.") from error
    if not stat.S_ISCHR(device.st_mode) or not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise WorkerError("The fixture worker requires read/write access to /dev/kvm.")
    if not os.access("/usr/bin/qemu-system-x86_64", os.X_OK):
        raise WorkerError("The QEMU executable is unavailable.")


def run_one(api, kernel, kernel_hash, initramfs, initramfs_hash):
    with worker_workspace() as workspace_root:
        return _run_one(api, kernel, kernel_hash, initramfs, initramfs_hash, workspace_root)


def _run_one(api, kernel, kernel_hash, initramfs, initramfs_hash, workspace_root):
    validate_execution_host()
    with stage_guest_images(
        kernel, kernel_hash, initramfs, initramfs_hash, workspace_root=workspace_root,
    ) as images:
        job = _run_claim(api, images.kernel, images.initramfs)
    if job is None:
        return "idle"
    job_id, lease, status = job
    return _complete_claim(api, job_id, lease, status)


def _run_claim(api, kernel, initramfs):
    claim = api.claim()
    if claim is None:
        return None
    job_id, lease, deadline = _claim_identity(claim)
    try:
        validate_claim_artifact(claim)
    except InvalidArtifact as error:
        raise WorkerError("Claim failed fixed-fixture artifact preflight.") from error

    cancelled = threading.Event()
    finished = threading.Event()
    heartbeat_errors = []
    thread = None
    try:
        def heartbeat_loop():
            while not finished.wait(HEARTBEAT_SECONDS):
                try:
                    if api.heartbeat(job_id, lease):
                        cancelled.set()
                        return
                except Exception as error:
                    heartbeat_errors.append(error)
                    cancelled.set()
                    return

        if api.heartbeat(job_id, lease):
            cancelled.set()
        remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
        if remaining <= 0:
            raise WorkerError("Claimed job deadline has expired.")
        thread = threading.Thread(target=heartbeat_loop, name="fixture-worker-heartbeat")
        thread.start()
        result = run_probe(
            kernel, initramfs,
            timeout=min(remaining, 90), cancel=cancelled,
        )
    finally:
        finished.set()
        if thread is not None and thread.ident is not None:
            thread.join()
    if heartbeat_errors:
        raise WorkerError("Lost worker heartbeat; execution was stopped.") from heartbeat_errors[0]
    cancellation_requested = api.heartbeat(job_id, lease)
    if cancelled.is_set() and not cancellation_requested:
        raise WorkerError("Execution stopped without a confirmed cancellation.")
    if cancellation_requested:
        status = "cancelled"
    elif (
        result.outcome == "exited" and result.exit_code == 0
        and result.output.splitlines().count(SUCCESS_MARKER) == 1
    ):
        status = "succeeded"
    else:
        status = "failed"
    return job_id, lease, status


def _complete_claim(api, job_id, lease, status):
    try:
        api.complete(job_id, lease, _result(status))
    except WorkerHttpError as error:
        if error.status != 409 or not api.heartbeat(job_id, lease):
            raise
        status = "cancelled"
        api.complete(job_id, lease, _result(status))
    return status


def run_continuously(api, kernel, kernel_hash, initramfs, initramfs_hash, poll_interval):
    validate_execution_host()
    with worker_workspace() as workspace_root:
        while True:
            with stage_guest_images(
                kernel, kernel_hash, initramfs, initramfs_hash, workspace_root=workspace_root,
            ) as images:
                while True:
                    job = _run_claim(api, images.kernel, images.initramfs)
                    if job is not None:
                        break
                    time.sleep(poll_interval)
            job_id, lease, status = job
            status = _complete_claim(api, job_id, lease, status)
            print(f"Fixture worker: {status}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experimental-fixed-fixture", action="store_true", required=True)
    parser.add_argument("--api-port", type=int, required=True)
    parser.add_argument("--worker-id", required=True)
    parser.add_argument("--continuous", action="store_true")
    parser.add_argument("--poll-interval", type=int, choices=range(1, 61), default=5)
    parser.add_argument("--kernel", type=Path, required=True)
    parser.add_argument("--kernel-sha256", required=True)
    parser.add_argument("--initramfs", type=Path, required=True)
    parser.add_argument("--initramfs-sha256", required=True)
    args = parser.parse_args()
    previous_handlers = {}
    try:
        for signal_number in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signal_number] = signal.signal(signal_number, _handle_shutdown)
        api = WorkerApi(args.api_port, args.worker_id, os.environ.get("JOB_WORKER_TOKEN"))
        if args.continuous:
            run_continuously(
                api, args.kernel, args.kernel_sha256, args.initramfs, args.initramfs_sha256,
                args.poll_interval,
            )
        else:
            status = run_one(api, args.kernel, args.kernel_sha256, args.initramfs, args.initramfs_sha256)
            print(f"Fixture worker: {status}", flush=True)
            return 0
    except WorkerShutdown as error:
        print(f"Fixture worker stopped: {error}", file=sys.stderr)
        return error.exit_code
    except (WorkerError, WorkerWorkspaceError, ValueError, OSError) as error:
        print(f"Fixture worker failed: {error}", file=sys.stderr)
        return 1
    finally:
        for signal_number, handler in previous_handlers.items():
            signal.signal(signal_number, handler)


if __name__ == "__main__":
    raise SystemExit(main())
