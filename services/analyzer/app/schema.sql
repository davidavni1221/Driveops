-- Analyzer's own database: past investigations. Runbooks and past cases live in RAGFlow.
CREATE TABLE IF NOT EXISTS analyses (
    id             TEXT PRIMARY KEY,
    case_id        TEXT NOT NULL,
    run_id         TEXT NOT NULL,
    status         TEXT NOT NULL,          -- VALIDATED | REJECTED
    attempts       INTEGER NOT NULL,       -- 1, or 2 after a retry
    problems       TEXT NOT NULL,          -- what the validator found, JSON list
    output         TEXT NOT NULL,          -- the model's answer, JSON
    memory         TEXT NOT NULL,          -- what the memory returned, JSON
    prompt_version TEXT NOT NULL,
    model          TEXT NOT NULL,
    usage          TEXT NOT NULL,          -- tokens and seconds, JSON
    trace_id       TEXT,                   -- Langfuse trace (later step)
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS analyses_by_case ON analyses (case_id, created_at);
