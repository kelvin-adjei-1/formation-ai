"""Verify the local planning workflow. Creates test tasks using the standard library."""
import concurrent.futures
import hashlib
import http.cookiejar
import json
import os
import urllib.error
import urllib.request
import uuid

BASE = os.getenv("API_URL", "http://127.0.0.1:5080")
PASSWORD = os.environ["LOCAL_LOGIN_PASSWORD"]
cookies = http.cookiejar.CookieJar()
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))


def request(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json", "X-FormationAI-Request": "1"})
    try:
        with client.open(req, timeout=90) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, None


def create_task(project_id):
    description = "Smoke test: review a mock plan " + str(uuid.uuid4())
    status, created = request("/api/tasks", {"projectId": project_id, "description": description})
    assert status == 201 and created["status"] == "AwaitingPlanApproval"
    return description, created["runId"]


assert request("/health/ready")[0] == 200
assert request("/api/projects")[0] == 401
assert request("/api/session", {"password": "wrong"})[0] == 401
assert request("/api/session", {"password": PASSWORD})[0] == 200
assert request("/api/session")[1]["user"] == "local-user"
try:
    urllib.request.urlopen(urllib.request.Request(BASE + "/api/session", data=b'{}', headers={"Content-Type": "application/json"}), timeout=10)
    raise AssertionError("A request without the CSRF header was accepted")
except urllib.error.HTTPError as error:
    assert error.code == 403
status, projects = request("/api/projects")
assert status == 200 and len(projects) == 1
project_id = projects[0]["id"]
assert request("/api/tasks", {"projectId": project_id, "description": "short"})[0] == 400
assert request("/api/tasks", {"projectId": project_id, "description": " " * 15})[0] == 400
assert request("/api/tasks", {"projectId": project_id, "description": "x" * 4001})[0] == 400
assert request("/api/tasks", {"projectId": str(uuid.uuid4()), "description": "Valid but unknown project"})[0] == 404
description, run_id = create_task(project_id)
status, run = request("/api/runs/" + run_id)
assert status == 200 and run["description"] == description
assert run["baseCommit"] == projects[0]["baseCommit"] and run["revisionCount"] == 0
assert any(task["runId"] == run_id for task in request("/api/tasks")[1])
assert request("/api/runs/" + str(uuid.uuid4()))[0] == 404

status, plan = request("/api/runs/" + run_id + "/plan")
assert status == 200 and plan["version"] == 1 and plan["content"]["source"] == "deterministic-mock"
assert plan["baseCommit"] == projects[0]["baseCommit"]
assert json.loads(plan["contentJson"]) == plan["content"]
assert hashlib.sha256(plan["contentJson"].encode("utf-8")).hexdigest() == plan["artifactHash"]
assert len(plan["content"]["acceptanceCriteria"]) > 0
decision_path = "/api/runs/" + run_id + "/plan-approval"
decision = {"planVersion": plan["version"], "artifactHash": plan["artifactHash"], "baseCommit": plan["baseCommit"], "approved": True}
assert request(decision_path, {"planVersion": 1, "artifactHash": "x", "approved": True})[0] == 400
assert request(decision_path, {"planVersion": 1, "artifactHash": plan["artifactHash"]})[0] == 400
assert request(decision_path, {**decision, "planVersion": 2})[0] == 409
assert request(decision_path, {**decision, "artifactHash": "0" * 64})[0] == 409
assert request(decision_path, {**decision, "baseCommit": "0" * 40})[0] == 409
assert request("/api/runs/" + str(uuid.uuid4()) + "/plan-approval", decision)[0] == 404
status, result = request(decision_path, decision)
assert status == 200 and result["status"] == "PlanApproved"
assert request(decision_path, decision)[0] == 409
assert request("/api/runs/" + run_id)[1]["status"] == "PlanApproved"
assert request("/api/runs/" + run_id + "/plan")[1]["artifactHash"] == plan["artifactHash"]

_, rejected_id = create_task(project_id)
_, rejected_plan = request("/api/runs/" + rejected_id + "/plan")
rejected_path = "/api/runs/" + rejected_id + "/plan-approval"
rejection = {"planVersion": rejected_plan["version"], "artifactHash": rejected_plan["artifactHash"], "baseCommit": rejected_plan["baseCommit"], "approved": False}
assert request(rejected_path, rejection)[1]["status"] == "PlanRejected"
assert request(rejected_path, {**rejection, "approved": True})[0] == 409

_, race_id = create_task(project_id)
_, race_plan = request("/api/runs/" + race_id + "/plan")
race_path = "/api/runs/" + race_id + "/plan-approval"
race_decision = {"planVersion": race_plan["version"], "artifactHash": race_plan["artifactHash"], "baseCommit": race_plan["baseCommit"], "approved": True}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    statuses = list(pool.map(lambda _: request(race_path, race_decision)[0], range(2)))
assert sorted(statuses) == [200, 409], statuses
print("PASS: task validation, mock plan hash, approval, rejection, stale and concurrent decisions.")
print("Persistence check run ID:", run_id)
