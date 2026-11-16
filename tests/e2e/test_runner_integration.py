"""Exercise the authenticated preview-to-runner flow against a local stack."""
import http.cookiejar
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.error
import urllib.request
import uuid

BASE = os.getenv("API_URL", "http://127.0.0.1:5080").rstrip("/")
PASSWORD = os.environ["LOCAL_LOGIN_PASSWORD"]
ROOT = Path(__file__).resolve().parents[2]
HEADERS = {"Content-Type": "application/json", "X-FormationAI-Request": "1"}
client = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
)


def wait_for_api():
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(BASE + "/health/ready", timeout=3) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(0.5)
    raise RuntimeError(f"API did not become ready at {BASE}.")


def request(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers=HEADERS)
    try:
        with client.open(req, timeout=90) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        try:
            body = json.load(error)
        except (json.JSONDecodeError, UnicodeDecodeError):
            body = None
        return error.code, body


def run_launcher(run_id):
    return subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "scripts" / "run-approved-preview.ps1"),
            "-RunId",
            run_id,
            "-ApiBase",
            BASE,
        ],
        cwd=ROOT,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def main():
    wait_for_api()
    status, _ = request("/api/session", {"password": PASSWORD})
    assert status == 200, f"Sign-in failed: HTTP {status}"

    status, projects = request("/api/projects")
    assert status == 200 and len(projects) == 1, "Expected the pinned fixture project."
    project_id = projects[0]["id"]

    status, created = request(
        "/api/tasks",
        {
            "projectId": project_id,
            "description": "Verify the fixed runner integration " + str(uuid.uuid4()),
        },
    )
    assert status == 201, f"Task creation failed: HTTP {status}"
    run_id = created["runId"]

    status, plan = request(f"/api/runs/{run_id}/plan")
    if status != 200:
        raise AssertionError(f"Plan retrieval failed: HTTP {status}, response={plan}")
    assert plan["content"]["source"] == "deterministic-mock", (
        f"Expected a deterministic mock plan, got {plan['content']['source']}."
    )
    decision = {
        "planVersion": plan["version"],
        "artifactHash": plan["artifactHash"],
        "baseCommit": plan["baseCommit"],
        "approved": True,
    }
    status, _ = request(f"/api/runs/{run_id}/plan-approval", decision)
    assert status == 200, f"Plan approval failed: HTTP {status}"

    status, _ = request(
        f"/api/runs/{run_id}/preview",
        {key: decision[key] for key in ("planVersion", "artifactHash", "baseCommit")},
    )
    assert status == 200, f"Preview creation failed: HTTP {status}"

    status, preview = request(f"/api/runs/{run_id}/preview")
    assert status == 200 and preview["executionApproval"] is None, (
        "A plan approval must not authorize preview execution."
    )
    unauthorized = run_launcher(run_id)
    unauthorized_output = unauthorized.stdout + "\n" + unauthorized.stderr
    assert unauthorized.returncode != 0 and "not been approved for execution" in unauthorized_output, (
        f"The launcher must reject an unapproved preview; exit={unauthorized.returncode}:\n"
        f"{unauthorized_output[-2000:]}"
    )
    assert "building with" not in unauthorized_output.lower(), (
        "The launcher must reject before building or starting the runner."
    )

    status, approval = request(
        f"/api/runs/{run_id}/preview-approval",
        {
            "artifactHash": preview["diffHash"],
            "baseCommit": preview["baseCommit"],
            "approved": True,
        },
    )
    assert status == 200 and approval["decision"] == "Approved", (
        f"Preview approval failed: HTTP {status}"
    )
    status, preview = request(f"/api/runs/{run_id}/preview")
    assert status == 200 and preview["executionApproval"] == "Approved"
    process = run_launcher(run_id)
    if process.returncode:
        output = (process.stdout + "\n" + process.stderr)[-4000:]
        raise AssertionError(f"Restricted launcher failed ({process.returncode}):\n{output}")
    assert "PASS: pinned approved preview applied and fixture tests passed." in process.stdout, (
        "Launcher did not report a successful fixture run."
    )
    print("PASS: separate preview approval, fail-closed launcher, and restricted runner.")
    print("Runner output:")
    print(process.stdout.strip())


if __name__ == "__main__":
    main()
