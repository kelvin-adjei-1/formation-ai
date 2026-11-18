"""Verify job authorization against an explicitly designated disposable database."""
import hashlib
import os
import re
import subprocess
import urllib.parse
import uuid

import test_jobs


DATABASE = os.environ["FORMATIONAI_TEST_DATABASE"]
PORT = os.environ["FORMATIONAI_TEST_DATABASE_PORT"]
PSQL = os.environ.get("FORMATIONAI_TEST_PSQL", "psql")
api_url = urllib.parse.urlsplit(os.environ["API_URL"])
if not re.fullmatch(r"formationai_e2e_[0-9a-f]{12}", DATABASE):
    raise RuntimeError("The test database must use a disposable formationai_e2e_ name.")
if not PORT.isascii() or not PORT.isdigit() or not 1 <= int(PORT) <= 65535:
    raise RuntimeError("A valid disposable PostgreSQL port is required.")
if api_url.scheme != "http" or api_url.hostname != "127.0.0.1" or not api_url.port:
    raise RuntimeError("The test API must be explicitly configured on loopback.")


def sql(statement):
    result = subprocess.run(
        [
            PSQL, "-X", "-w", "-v", "ON_ERROR_STOP=1",
            "-h", "127.0.0.1", "-p", PORT, "-U", "postgres", "-d", DATABASE,
            "-t", "-A", "-c", statement,
        ],
        check=True, capture_output=True, text=True,
    )
    return result.stdout.strip()


def approved_job(project_id, description):
    run_id, plan, preview = test_jobs.create_approved_job(project_id, description)
    status, _ = test_jobs.request(f"/api/runs/{run_id}/preview-approval", {
        "artifactHash": preview["diffHash"],
        "baseCommit": preview["baseCommit"],
        "approved": True,
    })
    assert status == 200
    status, job, _, _ = test_jobs.create_job(run_id, plan, preview)
    assert status == 202
    return run_id, plan, preview, job["jobId"]


def main():
    assert sql("SELECT count(*) FROM projects") == "1"
    guard_id = str(uuid.uuid4())
    sql(f"""
        INSERT INTO projects(id,name,repository,base_commit)
        SELECT '{guard_id}', 'isolated-test-guard', repository, base_commit FROM projects
    """)
    assert test_jobs.request("/api/session", {"password": test_jobs.PASSWORD})[0] == 200
    status, projects = test_jobs.request("/api/projects")
    assert status == 200 and len(projects) == 2
    assert any(project["id"] == guard_id for project in projects), (
        "API and disposable database must refer to the same test stack."
    )
    project_id = next(project["id"] for project in projects if project["id"] != guard_id)

    run_id, plan, preview, job_id = approved_job(
        project_id, "Check stale execution approval " + str(uuid.uuid4())
    )
    run_id = str(uuid.UUID(run_id))
    job_id = str(uuid.UUID(job_id))
    assert sql(f"SELECT count(*) FROM execution_jobs WHERE id='{job_id}'") == "1"
    sql(f"UPDATE approvals SET approved=false WHERE run_id='{run_id}' AND gate='Execution'")

    status, _, _, _ = test_jobs.create_job(run_id, plan, preview)
    assert status == 409, status
    status, claim = test_jobs.request(
        "/internal/jobs/claim", method="POST", headers=test_jobs.worker_headers()
    )
    assert status == 204 and claim is None, (status, claim)
    status, failed = test_jobs.request(f"/api/jobs/{job_id}")
    assert status == 200 and failed["status"] == "failed"
    assert failed["failureCode"] == "approval_or_artifact_stale"

    run_id, plan, preview = test_jobs.create_approved_job(
        project_id, "Reject a changed preview before approval " + str(uuid.uuid4())
    )
    run_id = str(uuid.UUID(run_id))
    sql(f"UPDATE change_previews SET diff=diff || 'tampered' WHERE run_id='{run_id}'")
    assert test_jobs.request(f"/api/runs/{run_id}/preview")[0] == 409
    status, _ = test_jobs.request(f"/api/runs/{run_id}/preview-approval", {
        "artifactHash": preview["diffHash"], "baseCommit": preview["baseCommit"], "approved": True,
    })
    assert status == 409, status

    run_id, plan, preview = test_jobs.create_approved_job(
        project_id, "Reject a changed approved preview " + str(uuid.uuid4())
    )
    run_id = str(uuid.UUID(run_id))
    assert test_jobs.request(f"/api/runs/{run_id}/preview-approval", {
        "artifactHash": preview["diffHash"], "baseCommit": preview["baseCommit"], "approved": True,
    })[0] == 200
    sql(f"UPDATE change_previews SET diff=diff || 'tampered' WHERE run_id='{run_id}'")
    status, _, _, _ = test_jobs.create_job(run_id, plan, preview)
    assert status == 409, status

    run_id, plan, _ = test_jobs.create_approved_job(
        project_id, "Check patch size boundary " + str(uuid.uuid4())
    )
    run_id = str(uuid.UUID(run_id))
    boundary_hash = hashlib.sha256(b"a" * 65536).hexdigest()
    sql(f"UPDATE change_previews SET diff=repeat('a', 65536), diff_hash='{boundary_hash}' WHERE run_id='{run_id}'")
    status, boundary_preview = test_jobs.request(f"/api/runs/{run_id}/preview")
    assert status == 200 and len(boundary_preview["diff"].encode()) == 65536
    assert test_jobs.request(f"/api/runs/{run_id}/preview-approval", {
        "artifactHash": boundary_hash, "baseCommit": boundary_preview["baseCommit"], "approved": True,
    })[0] == 200
    status, boundary_job, _, _ = test_jobs.create_job(run_id, plan, boundary_preview)
    assert status == 202
    assert test_jobs.request(f"/api/jobs/{boundary_job['jobId']}/cancel", method="POST")[0] == 200

    for replacement in ("diff || 'tampered'", "repeat(chr(233), 32769)"):
        run_id, _, _, job_id = approved_job(
            project_id, "Reject changed claimed artifact " + str(uuid.uuid4())
        )
        run_id = str(uuid.UUID(run_id))
        job_id = str(uuid.UUID(job_id))
        sql(f"UPDATE change_previews SET diff={replacement} WHERE run_id='{run_id}'")
        status, claim = test_jobs.request(
            "/internal/jobs/claim", method="POST", headers=test_jobs.worker_headers()
        )
        assert status == 204 and claim is None, (status, claim)
        status, failed = test_jobs.request(f"/api/jobs/{job_id}")
        assert status == 200 and failed["status"] == "failed"
        assert failed["failureCode"] == "approval_or_artifact_stale"

    run_id, plan, preview, owned_job_id = approved_job(
        project_id, "Check cross owner access " + str(uuid.uuid4())
    )
    run_id = str(uuid.UUID(run_id))
    owned_job_id = str(uuid.UUID(owned_job_id))
    foreign_job_id = str(uuid.uuid4())
    sql(f"""
        INSERT INTO execution_jobs (
            id, run_id, project_id, owner_id, execution_approval_id, plan_version,
            plan_hash, artifact_hash, base_commit, operation, policy_version,
            idempotency_key, request_hash, status, deadline_at, completed_at
        )
        SELECT '{foreign_job_id}', run_id, project_id, 'other-owner', execution_approval_id,
            plan_version, plan_hash, artifact_hash, base_commit, operation, policy_version,
            '{foreign_job_id}', request_hash, 'cancelled', now()+interval '2 minutes', now()
        FROM execution_jobs WHERE id='{owned_job_id}'
    """)
    assert sql(f"SELECT count(*) FROM execution_jobs WHERE id='{foreign_job_id}'") == "1"
    assert test_jobs.request(f"/api/jobs/{foreign_job_id}")[0] == 404
    assert test_jobs.request(f"/api/jobs/{foreign_job_id}/cancel", method="POST")[0] == 404
    assert sql(f"SELECT status FROM execution_jobs WHERE id='{foreign_job_id}'") == "cancelled"

    sql(f"UPDATE tasks SET owner_id='other-owner' WHERE id=(SELECT task_id FROM runs WHERE id='{run_id}')")
    status, _, _, _ = test_jobs.create_job(run_id, plan, preview)
    assert status == 404, status
    status, claim = test_jobs.request(
        "/internal/jobs/claim", method="POST", headers=test_jobs.worker_headers()
    )
    assert status == 204 and claim is None, (status, claim)
    status, failed = test_jobs.request(f"/api/jobs/{owned_job_id}")
    assert status == 200 and failed["status"] == "failed"
    assert failed["failureCode"] == "approval_or_artifact_stale"
    print("PASS: stale approvals, changed artifacts, and cross-owner access are rejected.")


if __name__ == "__main__":
    main()
