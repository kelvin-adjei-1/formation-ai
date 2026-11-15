ALTER TABLE tasks ADD COLUMN owner_id text;
CREATE INDEX tasks_owner_created_idx ON tasks(owner_id, created_at DESC);
