CREATE TABLE projects (
 id uuid PRIMARY KEY,
 name text NOT NULL,
 repository text NOT NULL,
 base_commit text NOT NULL
);
CREATE TABLE tasks (
 id uuid PRIMARY KEY,
 project_id uuid NOT NULL REFERENCES projects(id),
 description text NOT NULL CHECK (length(description) BETWEEN 10 AND 4000),
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE runs (
 id uuid PRIMARY KEY,
 task_id uuid NOT NULL REFERENCES tasks(id),
 status text NOT NULL DEFAULT 'Submitted' CHECK (status IN ('Submitted','Planning','AwaitingPlanApproval','Implementing','Testing','Reviewing','AwaitingPublishApproval','Published','Failed','Cancelled')),
 base_commit text NOT NULL,
 revision_count integer NOT NULL DEFAULT 0 CHECK (revision_count BETWEEN 0 AND 2),
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE approvals (
 id uuid PRIMARY KEY,
 run_id uuid NOT NULL REFERENCES runs(id),
 gate text NOT NULL CHECK (gate IN ('Implementation','Publication')),
 artifact_hash text NOT NULL,
 actor_id text NOT NULL,
 approved boolean NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX tasks_created_at_idx ON tasks(created_at DESC);
