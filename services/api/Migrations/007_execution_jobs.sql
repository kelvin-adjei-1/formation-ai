CREATE TABLE execution_jobs (
 id uuid PRIMARY KEY,
 run_id uuid NOT NULL REFERENCES runs(id),
 project_id uuid NOT NULL REFERENCES projects(id),
 owner_id text NOT NULL,
 execution_approval_id uuid NOT NULL REFERENCES approvals(id),
 plan_version integer NOT NULL,
 plan_hash text NOT NULL CHECK (plan_hash ~ '^[0-9a-f]{64}$'),
 artifact_hash text NOT NULL CHECK (artifact_hash ~ '^[0-9a-f]{64}$'),
 base_commit text NOT NULL CHECK (base_commit ~ '^[0-9a-f]{40}$'),
 operation text NOT NULL CHECK (operation = 'apply_approved_patch_and_run_fixture_tests'),
 policy_version integer NOT NULL CHECK (policy_version > 0),
 idempotency_key text NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 128),
 request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
 status text NOT NULL DEFAULT 'queued'
   CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
 created_at timestamptz NOT NULL DEFAULT now(),
 started_at timestamptz,
 completed_at timestamptz,
 deadline_at timestamptz NOT NULL,
 lease_owner text,
 lease_token_hash bytea,
 lease_expires_at timestamptz,
 heartbeat_at timestamptz,
 cancel_requested_at timestamptz,
 exit_code integer,
 stdout_summary text NOT NULL DEFAULT '',
 stderr_summary text NOT NULL DEFAULT '',
 failure_code text,
 UNIQUE (owner_id, idempotency_key),
 FOREIGN KEY (run_id, plan_version) REFERENCES plan_versions(run_id, version),
 CHECK (deadline_at > created_at),
 CHECK (octet_length(stdout_summary) + octet_length(stderr_summary) <= 12288),
 CHECK (
   (status = 'queued' AND started_at IS NULL AND completed_at IS NULL
     AND lease_owner IS NULL AND lease_token_hash IS NULL AND lease_expires_at IS NULL)
   OR
   (status = 'running' AND started_at IS NOT NULL AND completed_at IS NULL
     AND lease_owner IS NOT NULL AND lease_token_hash IS NOT NULL
     AND octet_length(lease_token_hash) = 32 AND lease_expires_at IS NOT NULL)
   OR
   (status IN ('succeeded', 'failed', 'cancelled') AND completed_at IS NOT NULL
     AND lease_owner IS NULL AND lease_token_hash IS NULL AND lease_expires_at IS NULL)
 ),
 CHECK (
   (status IN ('queued', 'running') AND exit_code IS NULL)
   OR (status = 'succeeded' AND exit_code = 0)
   OR (status = 'failed' AND (exit_code IS NULL OR exit_code <> 0))
   OR status = 'cancelled'
 )
);

CREATE INDEX execution_jobs_claim_idx ON execution_jobs(status, created_at, id);
CREATE INDEX execution_jobs_owner_idx ON execution_jobs(owner_id, created_at DESC);
CREATE INDEX execution_jobs_lease_idx ON execution_jobs(lease_expires_at)
 WHERE status = 'running';
CREATE INDEX execution_jobs_retention_idx ON execution_jobs(completed_at)
 WHERE status IN ('succeeded', 'failed', 'cancelled');

CREATE TABLE execution_job_events (
 id uuid PRIMARY KEY,
 job_id uuid NOT NULL REFERENCES execution_jobs(id) ON DELETE CASCADE,
 event_type text NOT NULL CHECK (event_type IN
   ('requested', 'claimed', 'heartbeat', 'cancel_requested', 'succeeded',
    'failed', 'cancelled', 'lease_expired', 'result_redacted')),
 actor_type text NOT NULL CHECK (actor_type IN ('user', 'worker', 'system')),
 actor_id text NOT NULL,
 from_state text CHECK (from_state IS NULL OR from_state IN
   ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
 to_state text CHECK (to_state IS NULL OR to_state IN
   ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
 occurred_at timestamptz NOT NULL DEFAULT now(),
 metadata jsonb NOT NULL DEFAULT '{}'::jsonb
   CHECK (jsonb_typeof(metadata) = 'object' AND octet_length(metadata::text) <= 8192)
);

CREATE INDEX execution_job_events_job_idx
 ON execution_job_events(job_id, occurred_at, id);

CREATE FUNCTION enforce_execution_job_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
 IF ROW(NEW.run_id, NEW.project_id, NEW.owner_id, NEW.execution_approval_id,
        NEW.plan_version, NEW.plan_hash, NEW.artifact_hash, NEW.base_commit,
        NEW.operation, NEW.policy_version, NEW.idempotency_key, NEW.request_hash)
    IS DISTINCT FROM
    ROW(OLD.run_id, OLD.project_id, OLD.owner_id, OLD.execution_approval_id,
        OLD.plan_version, OLD.plan_hash, OLD.artifact_hash, OLD.base_commit,
        OLD.operation, OLD.policy_version, OLD.idempotency_key, OLD.request_hash) THEN
   RAISE EXCEPTION 'execution job identity is immutable';
 END IF;
 IF OLD.status <> NEW.status AND NOT (
   (OLD.status = 'queued' AND NEW.status IN ('running', 'failed', 'cancelled'))
   OR (OLD.status = 'running' AND NEW.status IN ('succeeded', 'failed', 'cancelled'))
 ) THEN
   RAISE EXCEPTION 'invalid execution job state transition: % -> %', OLD.status, NEW.status;
 END IF;
 RETURN NEW;
END;
$$;

CREATE TRIGGER execution_jobs_update_guard
 BEFORE UPDATE ON execution_jobs
 FOR EACH ROW EXECUTE FUNCTION enforce_execution_job_update();

CREATE FUNCTION prevent_execution_job_event_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'execution job events are append-only';
END;
$$;

CREATE TRIGGER execution_job_events_update_guard
 BEFORE UPDATE ON execution_job_events
 FOR EACH ROW EXECUTE FUNCTION prevent_execution_job_event_update();
