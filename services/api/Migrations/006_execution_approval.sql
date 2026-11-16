ALTER TABLE approvals DROP CONSTRAINT approvals_gate_check;
ALTER TABLE approvals ADD CONSTRAINT approvals_gate_check
 CHECK (gate IN ('Implementation', 'Execution', 'Publication'));

ALTER TABLE approvals ADD COLUMN project_id uuid REFERENCES projects(id);
ALTER TABLE approvals ADD CONSTRAINT approvals_execution_identity_check
 CHECK (gate <> 'Execution' OR
   (plan_version IS NOT NULL AND base_commit IS NOT NULL AND project_id IS NOT NULL));

CREATE UNIQUE INDEX one_execution_decision_per_artifact
 ON approvals(run_id, artifact_hash) WHERE gate = 'Execution';
