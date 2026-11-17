CREATE TABLE execution_job_completions (
  job_id uuid PRIMARY KEY REFERENCES execution_jobs(id) ON DELETE CASCADE,
  worker_id text NOT NULL CHECK (worker_id ~ '^[A-Za-z0-9._-]{1,64}$'),
  lease_token_hash bytea NOT NULL CHECK (octet_length(lease_token_hash) = 32),
  request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
  completed_at timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION prevent_execution_job_completion_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'execution job completion records are immutable';
END;
$$;

CREATE TRIGGER execution_job_completions_update_guard
  BEFORE UPDATE ON execution_job_completions
  FOR EACH ROW EXECUTE FUNCTION prevent_execution_job_completion_update();
