-- Telemetry's own database (spec §7). No other service reads it.
-- All tables are created now, also those used in later steps: without a migration
-- tool, adding a table later to a database that already has data is harder.
-- Times are ISO-8601 UTC strings. *_at = server time; ts = time written by the station.

CREATE TABLE IF NOT EXISTS stations (
    station_id TEXT PRIMARY KEY,
    name       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id            TEXT PRIMARY KEY,
    station_id        TEXT NOT NULL REFERENCES stations(station_id),
    disk_id           TEXT NOT NULL,
    stage             TEXT,                          -- NULL until the first event
    status            TEXT NOT NULL DEFAULT 'IN_PROGRESS'
                      CHECK (status IN ('IN_PROGRESS', 'FAILED', 'READY')),
    last_seq          INTEGER NOT NULL DEFAULT 0,    -- highest seq applied to this row
    bytes_done        INTEGER NOT NULL DEFAULT 0,
    bytes_total       INTEGER,
    last_progress_at  TEXT,                          -- last time bytes_done grew
    last_progress_seq INTEGER,                       -- seq of the event that last grew it
    last_report_at    TEXT,                          -- last time any event arrived
    -- The last_progress_seq a stall alert was already sent for. While it equals
    -- last_progress_seq, no new stall alert; once progress moves on, it can fire again.
    stall_alert_progress_seq INTEGER,
    created_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_by_disk ON runs (disk_id);

CREATE TABLE IF NOT EXISTS events (
    event_id    TEXT PRIMARY KEY,
    run_id      TEXT NOT NULL REFERENCES runs(run_id),
    seq         INTEGER NOT NULL,
    stage       TEXT NOT NULL,
    status      TEXT NOT NULL,
    bytes_done  INTEGER NOT NULL,
    bytes_total INTEGER NOT NULL,
    error_code  TEXT,
    message     TEXT NOT NULL DEFAULT '',
    ts          TEXT NOT NULL,
    payload     TEXT NOT NULL,   -- the event as received, to compare duplicates
    received_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_run ON events (run_id, seq);

CREATE TABLE IF NOT EXISTS log_lines (
    run_id    TEXT NOT NULL REFERENCES runs(run_id),
    stage     TEXT NOT NULL,
    line_no   INTEGER NOT NULL,  -- 1-based, as cited by the AI
    ts        TEXT NOT NULL,
    level     TEXT NOT NULL,
    component TEXT NOT NULL,
    text      TEXT NOT NULL,     -- the full original line
    PRIMARY KEY (run_id, stage, line_no)
);

CREATE TABLE IF NOT EXISTS outbox (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id   TEXT NOT NULL UNIQUE,   -- lets Cases drop duplicates
    payload      TEXT NOT NULL,          -- JSON sent to SQS
    created_at   TEXT NOT NULL,
    published_at TEXT,                   -- NULL = still waiting to be sent
    attempts     INTEGER NOT NULL DEFAULT 0,
    last_error   TEXT
);
CREATE INDEX IF NOT EXISTS outbox_pending ON outbox (published_at, id);
