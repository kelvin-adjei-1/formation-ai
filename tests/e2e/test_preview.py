"""Verify the approved fixture-only preview against an isolated mock stack."""
import concurrent.futures
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path
import subprocess
import tempfile
import urllib.error
import urllib.request
import uuid

BASE = os.getenv("API_URL", "http://127.0.0.1:5080")
PASSWORD = os.environ["LOCAL_LOGIN_PASSWORD"]
ROOT = Path(__file__).resolve().parents[2]
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def request(path, body=None, opener=client, csrf=True):
    headers = {"Content-Type": "application/json"}
    if csrf:
        headers["X-FormationAI-Request"] = "1"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers=headers)
    try:
        with opener.open(req, timeout=90) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, None


def create(project):
    status, task = request("/api/tasks", {"projectId": project, "description": "Preview test " + str(uuid.uuid4())})
    assert status == 201
    run = task["runId"]
    status, plan = request(f"/api/runs/{run}/plan")
    assert status == 200 and plan["content"]["source"] == "deterministic-mock"
    decision = {"planVersion": plan["version"], "artifactHash": plan["artifactHash"], "baseCommit": plan["baseCommit"]}
    return run, decision


anonymous = urllib.request.build_opener()
assert request("/api/runs/" + str(uuid.uuid4()) + "/preview", opener=anonymous)[0] == 401
assert request("/api/session", {"password": PASSWORD})[0] == 200
status, projects = request("/api/projects")
assert status == 200 and len(projects) == 1
run, decision = create(projects[0]["id"])
path = f"/api/runs/{run}/preview"
assert request(path)[0] == 404
assert request(path, decision, opener=anonymous)[0] == 401
assert request(path, decision, csrf=False)[0] == 403
assert request(path, {})[0] == 400
assert request(path, decision)[0] == 409
assert request(f"/api/runs/{uuid.uuid4()}/preview", decision)[0] == 404
assert request(f"/api/runs/{run}/plan-approval", {**decision, "approved": True})[0] == 200
for bad in ({"planVersion": decision["planVersion"] + 1}, {"artifactHash": "0" * 64}, {"baseCommit": "0" * 40}):
    assert request(path, {**decision, **bad})[0] == 409
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    statuses = list(pool.map(lambda _: request(path, decision)[0], range(2)))
assert statuses == [200, 200], statuses
status, preview = request(path)
assert status == 200 and preview["source"] == "fixture-template"
assert preview["executionApproval"] is None
assert preview["planVersion"] == decision["planVersion"] and preview["planHash"] == decision["artifactHash"]
assert preview["baseCommit"] == decision["baseCommit"]
assert hashlib.sha256(preview["diff"].encode()).hexdigest() == preview["diffHash"]
assert request(path, decision)[0] == 200 and request(path)[1] == preview

execution_decision = {
    "artifactHash": preview["diffHash"],
    "baseCommit": preview["baseCommit"],
    "approved": True,
}
assert request(f"/api/runs/{run}/preview-approval", execution_decision, opener=anonymous)[0] == 401
assert request(f"/api/runs/{run}/preview-approval", execution_decision, csrf=False)[0] == 403
assert request(f"/api/runs/{run}/preview-approval", {
    **execution_decision, "baseCommit": "0" * 40
})[0] == 409
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    statuses = list(pool.map(
        lambda _: request(f"/api/runs/{run}/preview-approval", execution_decision)[0],
        range(2),
    ))
assert sorted(statuses) == [200, 409], statuses
status, preview = request(path)
assert status == 200 and preview["executionApproval"] == "Approved"
assert request(f"/api/runs/{run}/preview-approval", execution_decision)[0] == 409
assert request(f"/api/runs/{run}/preview-approval", {
    **execution_decision, "artifactHash": "0" * 64
})[0] == 409

with tempfile.TemporaryDirectory() as temp:
    repo = Path(temp) / "fixture"
    subprocess.run(["git", "clone", "--quiet", str(ROOT / "tests" / "fixtures" / "sample-api.bundle"), str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "advice.detachedHead=false", "checkout", "--quiet", preview["baseCommit"]], check=True)
    subprocess.run(["git", "-C", str(repo), "apply", "--check", "-"], input=preview["diff"].encode(), check=True)

rejected, rejection = create(projects[0]["id"])
assert request(f"/api/runs/{rejected}/plan-approval", {**rejection, "approved": False})[0] == 200
assert request(f"/api/runs/{rejected}/preview", rejection)[0] == 409
execution_rejected, rejected_decision = create(projects[0]["id"])
assert request(f"/api/runs/{execution_rejected}/plan-approval", {**rejected_decision, "approved": True})[0] == 200
assert request(f"/api/runs/{execution_rejected}/preview", rejected_decision)[0] == 200
status, rejected_preview = request(f"/api/runs/{execution_rejected}/preview")
assert status == 200 and rejected_preview["executionApproval"] is None
assert request(f"/api/runs/{execution_rejected}/preview-approval", {
    "artifactHash": rejected_preview["diffHash"],
    "baseCommit": rejected_preview["baseCommit"],
    "approved": False,
})[0] == 200
assert request(f"/api/runs/{execution_rejected}/preview")[1]["executionApproval"] == "Rejected"
print("PASS: preview authorization, separate execution approval, concurrency, integrity, and patch applicability.")
print("Preview run ID:", run)
