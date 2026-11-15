ALTER TABLE runs DROP CONSTRAINT runs_status_check;
ALTER TABLE runs ADD CONSTRAINT runs_status_check CHECK (status IN
 ('Submitted','Planning','AwaitingPlanApproval','PlanApproved','PlanRejected',
  'Implementing','Testing','Reviewing','AwaitingPublishApproval','Published','Failed','Cancelled'));

CREATE TABLE plan_versions (
 id uuid PRIMARY KEY,
 run_id uuid NOT NULL REFERENCES runs(id),
 version integer NOT NULL CHECK (version > 0),
 content text NOT NULL,
 artifact_hash text NOT NULL CHECK (artifact_hash ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE (run_id, version)
);

ALTER TABLE approvals ADD COLUMN plan_version integer;
CREATE UNIQUE INDEX one_implementation_decision_per_version
 ON approvals(run_id, plan_version) WHERE gate = 'Implementation' AND plan_version IS NOT NULL;
