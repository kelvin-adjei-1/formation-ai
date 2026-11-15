CREATE TABLE change_previews (
 run_id uuid PRIMARY KEY REFERENCES runs(id),
 plan_version integer NOT NULL,
 plan_hash text NOT NULL CHECK (plan_hash ~ '^[0-9a-f]{64}$'),
 base_commit text NOT NULL CHECK (base_commit ~ '^[0-9a-f]{40}$'),
 diff text NOT NULL,
 diff_hash text NOT NULL CHECK (diff_hash ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY (run_id, plan_version) REFERENCES plan_versions(run_id, version)
);
