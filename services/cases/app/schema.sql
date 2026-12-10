-- Cases' own database (spec §7). No other service reads it.
-- Times are ISO-8601 UTC strings (server time).

CREATE TABLE IF NOT EXISTS cases (
    case_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    type           TEXT NOT NULL CHECK (type IN ('ALERT', 'TICKET')),
    status         TEXT NOT NULL DEFAULT 'OPEN'
                   CHECK (status IN ('OPEN', 'INVESTIGATING', 'ASSIGNED', 'RESOLVED')),
    disk_id        TEXT NOT NULL,
    run_id         TEXT,            -- a ticket may not be linked to a run yet
    station_id     TEXT,
    stage          TEXT,            -- alerts: the stage that failed or stalled
    error_code     TEXT,            -- alerts: UPLOAD_DISK_REMOVED, UPLOAD_NO_PROGRESS, ...
    requester_team TEXT,            -- tickets: who asked
    description    TEXT NOT NULL DEFAULT '',
    owner_team     TEXT,            -- NULL until the operator assigns (spec §3)
    details        TEXT NOT NULL DEFAULT '{}',  -- JSON from the alert, e.g. last progress
    opened_at      TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS cases_by_status ON cases (status, updated_at);
-- FR2: one alert case per run + stage + error code; a recurrence reopens it.
CREATE UNIQUE INDEX IF NOT EXISTS one_alert_case
    ON cases (run_id, stage, error_code) WHERE type = 'ALERT';

-- The case history (FR5): every action with who and when.
CREATE TABLE IF NOT EXISTS case_actions (
    action_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL REFERENCES cases(case_id),
    type        TEXT NOT NULL,      -- OPENED, STATUS_CHANGED, ASSIGNED, NOTE, REOPENED, ...
    user        TEXT NOT NULL,      -- operator name, or "system" for alerts
    from_status TEXT,
    to_status   TEXT,
    owner_team  TEXT,
    note        TEXT NOT NULL DEFAULT '',
    at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS actions_by_case ON case_actions (case_id, action_id);

-- SQS messages already handled (idempotent consumer, spec §5). Used in step 3.
CREATE TABLE IF NOT EXISTS processed_messages (
    message_id   TEXT PRIMARY KEY,
    case_id      INTEGER REFERENCES cases(case_id),
    processed_at TEXT NOT NULL
);
