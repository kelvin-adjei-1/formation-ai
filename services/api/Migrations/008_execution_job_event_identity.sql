ALTER TABLE execution_job_events
  ADD COLUMN artifact_hash text,
  ADD COLUMN base_commit text,
  ADD COLUMN policy_version integer;

UPDATE execution_job_events e
SET artifact_hash = j.artifact_hash,
    base_commit = j.base_commit,
    policy_version = j.policy_version
FROM execution_jobs j
WHERE j.id = e.job_id;

ALTER TABLE execution_job_events
  ALTER COLUMN artifact_hash SET NOT NULL,
  ALTER COLUMN base_commit SET NOT NULL,
  ALTER COLUMN policy_version SET NOT NULL,
  ADD CONSTRAINT execution_job_events_artifact_hash_check
    CHECK (artifact_hash ~ '^[0-9a-f]{64}$'),
  ADD CONSTRAINT execution_job_events_base_commit_check
    CHECK (base_commit ~ '^[0-9a-f]{40}$'),
  ADD CONSTRAINT execution_job_events_policy_version_check
    CHECK (policy_version > 0);

CREATE FUNCTION bind_execution_job_event_identity() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  SELECT artifact_hash, base_commit, policy_version
  INTO NEW.artifact_hash, NEW.base_commit, NEW.policy_version
  FROM execution_jobs
  WHERE id = NEW.job_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'execution job event references a missing job';
  END IF;
  RETURN NEW;
END;
$$;

CREATE TRIGGER execution_job_events_identity_guard
  BEFORE INSERT ON execution_job_events
  FOR EACH ROW EXECUTE FUNCTION bind_execution_job_event_identity();
