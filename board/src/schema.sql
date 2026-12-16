-- These tables supplement bd-core. The engine remains the owner of issues, dependencies and leases.
CREATE TABLE IF NOT EXISTS teams_tasks (
    id TEXT PRIMARY KEY REFERENCES issues(id) ON DELETE CASCADE,
    created_by TEXT,
    created_at INTEGER NOT NULL,
    legacy_assignee TEXT,
    state_override TEXT,
    has_details INTEGER NOT NULL DEFAULT 1,
    result TEXT,
    request_key TEXT,
    failures INTEGER NOT NULL DEFAULT 0,
    block_kind TEXT,
    block_recurrences INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS teams_request_key ON teams_tasks(request_key) WHERE state_override IS NOT 'archived';
CREATE VIEW IF NOT EXISTS teams_list AS
    SELECT t.id,t.created_at,coalesce(t.state_override,CASE i.status
      WHEN 'open' THEN CASE WHEN i.is_blocked THEN 'todo' ELSE 'ready' END
      WHEN 'in_progress' THEN 'running' WHEN 'closed' THEN 'done'
      WHEN 'blocked' THEN 'blocked' WHEN 'deferred' THEN 'scheduled' WHEN 'pinned' THEN 'archived'
    END) AS status FROM teams_tasks t JOIN issues i USING(id);
CREATE TABLE IF NOT EXISTS teams_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES teams_tasks(id) ON DELETE CASCADE,
    lease_token INTEGER UNIQUE,
    owner TEXT,
    status TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    ended_at INTEGER,
    outcome TEXT,
    summary TEXT,
    links TEXT NOT NULL DEFAULT 'null'
);
CREATE INDEX IF NOT EXISTS teams_runs_task ON teams_runs(task_id,started_at,id);
CREATE TABLE IF NOT EXISTS teams_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES teams_tasks(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    at INTEGER NOT NULL,
    run_id INTEGER,
    actor TEXT
);
CREATE INDEX IF NOT EXISTS teams_events_task ON teams_events(task_id,id);
CREATE TABLE IF NOT EXISTS teams_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES teams_tasks(id) ON DELETE CASCADE,
    author TEXT,
    at INTEGER NOT NULL,
    body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS teams_comments_task ON teams_comments(task_id,at,id);
CREATE TABLE IF NOT EXISTS teams_import (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    json_sha256 TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teams_transitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES teams_tasks(id) ON DELETE CASCADE,
    at_ms INTEGER NOT NULL,
    actor TEXT NOT NULL,
    kind TEXT NOT NULL,
    field TEXT NOT NULL,
    before_json TEXT NOT NULL,
    after_json TEXT NOT NULL,
    run_id INTEGER,
    core_head INTEGER NOT NULL,
    core_transaction INTEGER
);
CREATE INDEX IF NOT EXISTS teams_transitions_field ON teams_transitions(task_id,field,id);
CREATE INDEX IF NOT EXISTS teams_transitions_time ON teams_transitions(at_ms,id);
CREATE TABLE IF NOT EXISTS teams_history_generation (
    id INTEGER PRIMARY KEY CHECK(id=1),
    generation TEXT NOT NULL
);
INSERT OR IGNORE INTO teams_history_generation VALUES (1,lower(hex(randomblob(16))));

-- Retain membership evidence for a recorded deletion, without retaining its payload.
CREATE TABLE IF NOT EXISTS teams_history_removals (
    task_id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL REFERENCES events(seq) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS teams_history_removals_seq ON teams_history_removals(seq);
CREATE TRIGGER IF NOT EXISTS teams_record_history_removal
AFTER DELETE ON teams_tasks
WHEN NOT EXISTS (SELECT 1 FROM issues WHERE id=OLD.id)
BEGIN
    INSERT INTO teams_history_removals(task_id,seq)
    SELECT OLD.id,e.seq FROM events e
    WHERE e.tx=(SELECT tx FROM events ORDER BY seq DESC LIMIT 1)
      AND ((e.op='deleted' AND e.issue_id=OLD.id)
        OR (e.op IN ('purged','run_compacted') AND EXISTS (
            SELECT 1 FROM json_each(e.data,'$.ids') WHERE type='text' AND value=OLD.id
        )))
    ORDER BY e.seq DESC LIMIT 1
    ON CONFLICT(task_id) DO UPDATE SET seq=excluded.seq;
END;

CREATE TRIGGER IF NOT EXISTS teams_reset_history_removal
AFTER INSERT ON teams_tasks
BEGIN
    DELETE FROM teams_history_removals WHERE task_id=NEW.id;
END;

CREATE TABLE IF NOT EXISTS teams_project (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name TEXT NOT NULL
);
