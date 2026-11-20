"""Verify durable execution-job APIs against an isolated mock stack."""
import concurrent.futures
import hashlib
import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.request
import uuid

BASE = os.getenv("API_URL", "http://127.0.0.1:5080").rstrip("/")
PASSWORD = os.environ["LOCAL_LOGIN_PASSWORD"]
WORKER_TOKEN = os.environ["JOB_WORKER_TOKEN"]
HEADERS = {"Content-Type": "application/json", "X-FormationAI-Request": "1"}
client = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
)


def request(path, body=None, *, method=None, headers=None, opener=client):
    request_headers = dict(HEADERS if headers is None else headers)
    if body is not None:
        data = json.dumps(body).encode()
    else:
        data = None
    req = urllib.request.Request(
        BASE + path,
        data=data,
        headers=request_headers,
        method=method or ("POST" if body is not None else "GET"),
    )
    try:
        with opener.open(req, timeout=90) as response:
            if response.status == 204:
                return response.status, None
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        try:
            result = json.load(error)
        except (json.JSONDecodeError, UnicodeDecodeError):
            result = None
        return error.code, result


def worker_headers(worker_id="worker-test", lease=None, token=WORKER_TOKEN):
    headers = {
        "Content-Type": "application/json",
        "X-FormationAI-Worker-Token": token,
        "X-FormationAI-Worker-Id": worker_id,
    }
    if lease is not None:
        headers["X-FormationAI-Job-Lease"] = lease
    return headers


def create_approved_job(project_id, description):
    status, task = request(
        "/api/tasks", {"projectId": project_id, "description": description}
    )
    assert status == 201, (status, task)
    run_id = task["runId"]
    status, plan = request(f"/api/runs/{run_id}/plan")
    assert status == 200 and plan["content"]["source"] == "deterministic-mock"
    decision = {
        "planVersion": plan["version"],
        "artifactHash": plan["artifactHash"],
        "baseCommit": plan["baseCommit"],
    }
    assert request(
        f"/api/runs/{run_id}/plan-approval",
        {**decision, "approved": True},
    )[0] == 200
    assert request(
        f"/api/runs/{run_id}/preview",
        {
            "planVersion": plan["version"],
            "artifactHash": plan["artifactHash"],
            "baseCommit": plan["baseCommit"],
        },
    )[0] == 200
    status, preview = request(f"/api/runs/{run_id}/preview")
    assert status == 200
    return run_id, plan, preview


def create_job(run_id, plan, preview, key=None):
    key = key or str(uuid.uuid4())
    body = {
        "planVersion": plan["version"],
        "planHash": plan["artifactHash"],
        "artifactHash": preview["diffHash"],
        "baseCommit": preview["baseCommit"],
        "operation": "apply_approved_patch_and_run_fixture_tests",
    }
    headers = {**HEADERS, "Idempotency-Key": key}
    status, result = request(f"/api/runs/{run_id}/jobs", body, headers=headers)
    return status, result, body, headers


def main():
    anonymous = urllib.request.build_opener()
    assert request("/api/session", {"password": PASSWORD})[0] == 200
    status, projects = request("/api/projects")
    assert status == 200 and len(projects) == 1
    project_id = projects[0]["id"]

    run_id, plan, preview = create_approved_job(
        project_id, "Create a durable job test " + str(uuid.uuid4())
    )
    body = {
        "planVersion": plan["version"],
        "planHash": plan["artifactHash"],
        "artifactHash": preview["diffHash"],
        "baseCommit": preview["baseCommit"],
        "operation": "apply_approved_patch_and_run_fixture_tests",
    }
    job_url = f"/api/runs/{run_id}/jobs"
    assert request(job_url, body, headers={**HEADERS, "Idempotency-Key": "missing-auth"},
                   opener=anonymous)[0] == 401
    assert request(job_url, body, headers={"Content-Type": "application/json",
                                           "Idempotency-Key": "missing-csrf"})[0] == 403
    assert request(job_url, body)[0] == 400
    assert request(
        job_url, {**body, "artifactHash": "not-a-hash"},
        headers={**HEADERS, "Idempotency-Key": "malformed-artifact"},
    )[0] == 400
    assert request(job_url, {**body, "operation": "run arbitrary shell"})[0] == 400
    assert request(
        job_url, body, headers={**HEADERS, "Idempotency-Key": "no-execution-approval"}
    )[0] == 409
    assert request(f"/api/runs/{run_id}/preview-approval", {
        "artifactHash": preview["diffHash"],
        "baseCommit": preview["baseCommit"],
        "approved": True,
    })[0] == 200
    assert request(
        job_url, {**body, "artifactHash": "0" * 64},
        headers={**HEADERS, "Idempotency-Key": "changed-artifact"},
    )[0] == 409
    assert request(
        job_url, {**body, "baseCommit": "0" * 40},
        headers={**HEADERS, "Idempotency-Key": "changed-base-commit"},
    )[0] == 409

    status, created, body, headers = create_job(run_id, plan, preview)
    assert status == 202 and created["status"] == "queued", (status, created)
    job_id = created["jobId"]
    unclaimed_worker = worker_headers(lease="0" * 64)
    assert request(
        f"/internal/jobs/{job_id}/heartbeat",
        method="POST",
        headers=unclaimed_worker,
    )[0] == 409
    assert request(
        f"/internal/jobs/{job_id}/complete",
        {
            "status": "succeeded", "exitCode": 0,
            "stdoutSummary": "", "stderrSummary": "",
        },
        headers=unclaimed_worker,
    )[0] == 409
    status, replay = request(f"/api/runs/{run_id}/jobs", body, headers=headers)
    assert status == 200 and replay["jobId"] == job_id and replay["replayed"]
    assert request(
        f"/api/runs/{run_id}/jobs",
        {**body, "baseCommit": "0" * 40},
        headers=headers,
    )[0] == 409
    status, job = request(f"/api/jobs/{job_id}")
    assert status == 200 and job["status"] == "queued"
    assert request(f"/api/jobs/{uuid.uuid4()}")[0] == 404

    # A second job provides the concurrent-claim case.
    run_two, plan_two, preview_two = create_approved_job(
        project_id, "Check atomic job claims " + str(uuid.uuid4())
    )
    assert request(f"/api/runs/{run_two}/preview-approval", {
        "artifactHash": preview_two["diffHash"],
        "baseCommit": preview_two["baseCommit"],
        "approved": True,
    })[0] == 200

    status_two, created_two, body_two, headers_two = create_job(
        run_two, plan_two, preview_two
    )
    assert status_two == 202

    claim_url = "/internal/jobs/claim"
    assert request(claim_url, method="POST", headers=worker_headers(token="wrong"))[0] == 401

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(
            lambda _: request(claim_url, method="POST", headers=worker_headers()),
            range(2),
        ))
    successful_claims = [result for status, result in claims if status == 200]
    assert len(successful_claims) == 2, claims
    assert len({claim["jobId"] for claim in successful_claims}) == 2
    assert {claim["jobId"] for claim in successful_claims} == {
        created["jobId"], created_two["jobId"]
    }
    for claim in successful_claims:
        assert claim["operation"] == body["operation"]
        assert hashlib.sha256(claim["patch"].encode()).hexdigest() == claim["artifactHash"]

    claim = next(item for item in successful_claims if item["jobId"] == created["jobId"])
    job_id = claim["jobId"]
    worker = worker_headers(lease=claim["leaseToken"])
    assert request(f"/internal/jobs/{job_id}/heartbeat", method="POST",
                   headers=worker_headers(lease="0" * 64))[0] == 409
    status, beat = request(f"/internal/jobs/{job_id}/heartbeat", method="POST", headers=worker)
    assert status == 200 and beat["status"] == "running"
    assert request(f"/internal/jobs/{job_id}/complete", {
        "status": "succeeded", "exitCode": 0,
        "stdoutSummary": "x" * (12 * 1024 + 1), "stderrSummary": "",
    }, headers=worker)[0] == 400
    completion = {
        "status": "succeeded", "exitCode": 0,
        "stdoutSummary": "fixture tests passed", "stderrSummary": "",
    }
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        completion_race = list(pool.map(
            lambda _: request(
                f"/internal/jobs/{job_id}/complete", completion, headers=worker
            ),
            range(2),
        ))
    assert all(status == 200 for status, _ in completion_race), completion_race
    assert sum(bool(result.get("replayed")) for _, result in completion_race) == 1
    assert request(
        f"/internal/jobs/{job_id}/complete",
        {**completion, "stdoutSummary": "different result"},
        headers=worker,
    )[0] == 409
    status, completed = request(f"/api/jobs/{job_id}")
    assert status == 200 and completed["status"] == "succeeded"
    assert completed["stdoutSummary"] == "fixture tests passed"
    status, terminal_replay = request(
        f"/api/runs/{run_id}/jobs", body, headers=headers
    )
    assert status == 200 and terminal_replay["jobId"] == job_id
    assert terminal_replay["status"] == "succeeded" and terminal_replay["replayed"]
    assert request(f"/internal/jobs/{job_id}/heartbeat", method="POST",
                   headers=worker)[0] == 409
    failed_claim = next(item for item in successful_claims if item["jobId"] == created_two["jobId"])
    assert request(f"/internal/jobs/{created_two['jobId']}/complete", {
        "status": "failed", "exitCode": 1,
        "stdoutSummary": "", "stderrSummary": "test failure",
    }, headers=worker_headers(lease=failed_claim["leaseToken"]))[0] == 200
    assert request(f"/api/jobs/{created_two['jobId']}")[1]["status"] == "failed"

    # Running cancellation stays nonterminal until the worker confirms cleanup.
    run_three, plan_three, preview_three = create_approved_job(
        project_id, "Check job cancellation " + str(uuid.uuid4())
    )
    assert request(f"/api/runs/{run_three}/preview-approval", {
        "artifactHash": preview_three["diffHash"],
        "baseCommit": preview_three["baseCommit"],
        "approved": True,
    })[0] == 200
    status_three, created_three, _, _ = create_job(run_three, plan_three, preview_three)
    assert status_three == 202
    status, running = request(claim_url, method="POST", headers=worker_headers())
    assert status == 200 and running["jobId"] == created_three["jobId"]
    running_worker = worker_headers(lease=running["leaseToken"])
    status, cancelled_request = request(
        f"/api/jobs/{created_three['jobId']}/cancel", method="POST"
    )
    assert status == 200 and cancelled_request["status"] == "running"
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        cancellation_race = list(pool.map(
            lambda _: request(
                f"/api/jobs/{created_three['jobId']}/cancel", method="POST"
            ),
            range(2),
        ))
    assert all(status == 200 for status, _ in cancellation_race), cancellation_race
    assert all(result["status"] == "running" and result["cancellationRequested"]
               for _, result in cancellation_race)
    status, heartbeat = request(
        f"/internal/jobs/{created_three['jobId']}/heartbeat",
        method="POST", headers=running_worker,
    )
    assert status == 200 and heartbeat["cancellationRequested"]
    assert request(f"/internal/jobs/{created_three['jobId']}/complete", {
        "status": "cancelled", "exitCode": None,
        "stdoutSummary": "", "stderrSummary": "",
    }, headers=running_worker)[0] == 200
    assert request(f"/api/jobs/{created_three['jobId']}")[1]["status"] == "cancelled"

    run_four, plan_four, preview_four = create_approved_job(
        project_id, "Check queued job cancellation " + str(uuid.uuid4())
    )
    assert request(f"/api/runs/{run_four}/preview-approval", {
        "artifactHash": preview_four["diffHash"],
        "baseCommit": preview_four["baseCommit"],
        "approved": True,
    })[0] == 200
    status_four, created_four, _, _ = create_job(run_four, plan_four, preview_four)
    assert status_four == 202
    status, cancelled = request(
        f"/api/jobs/{created_four['jobId']}/cancel", method="POST"
    )
    assert status == 200 and cancelled["status"] == "cancelled"
    status, cancelled_again = request(
        f"/api/jobs/{created_four['jobId']}/cancel", method="POST"
    )
    assert status == 200 and cancelled_again["status"] == "cancelled"

    run_five, plan_five, preview_five = create_approved_job(
        project_id, "Check expired job lease " + str(uuid.uuid4())
    )
    assert request(f"/api/runs/{run_five}/preview-approval", {
        "artifactHash": preview_five["diffHash"],
        "baseCommit": preview_five["baseCommit"],
        "approved": True,
    })[0] == 200
    status_five, created_five, _, _ = create_job(run_five, plan_five, preview_five)
    assert status_five == 202
    status, expired_claim = request(claim_url, method="POST", headers=worker_headers())
    assert status == 200 and expired_claim["jobId"] == created_five["jobId"]
    expired_worker = worker_headers(lease=expired_claim["leaseToken"])
    expiry_deadline = time.monotonic() + 40
    status, expired = request(f"/api/jobs/{created_five['jobId']}")
    while status == 200 and expired["status"] == "running" and time.monotonic() < expiry_deadline:
        time.sleep(1)
        status, expired = request(f"/api/jobs/{created_five['jobId']}")
    assert status == 200 and expired["status"] == "failed"
    assert expired["failureCode"] == "worker_lease_expired"
    assert request(
        f"/internal/jobs/{created_five['jobId']}/heartbeat",
        method="POST",
        headers=expired_worker,
    )[0] == 409
    assert request(f"/internal/jobs/{created_five['jobId']}/complete", {
        "status": "succeeded", "exitCode": 0,
        "stdoutSummary": "late completion", "stderrSummary": "",
    }, headers=expired_worker)[0] == 409
    restarted_worker = worker_headers(worker_id="worker-after-restart")
    status, recovered_claim = request(claim_url, method="POST", headers=restarted_worker)
    assert status == 204 and recovered_claim is None
    print("PASS: job lifecycle, lease-expiry recovery without requeue, and stale-worker rejection.")


if __name__ == "__main__":
    main()
