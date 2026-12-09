"""Log ingestion and reading.

Reading is by line range, or a search (level and/or text) that returns matching
lines with their original numbers, so a match can be opened in the full log.

A stage log arrives in numbered batches. Line numbers are the identity of a line
(the AI cites them), so the rules are strict:
- a batch that repeats lines already stored is fine if the text is identical
  (a retry), and only the new lines are added;
- the same line number with different text is a conflict (409);
- a batch that would leave a hole in the numbering is rejected (422).
"""

import re
import sqlite3

from app import db
from app.models import (
    STAGES,
    LogBatch,
    LogBatchResult,
    LogLine,
    LogPage,
    Run,
    RunContext,
    StageLogInfo,
    StoredEvent,
)
from shared.errors import ConflictError, InvalidInputError, NotFoundError

LINE = re.compile(
    r"^(?P<ts>\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z) "
    r"(?P<level>DEBUG|INFO|WARN|ERROR) "
    r"\[(?P<component>[a-z_]+)\] \S"
)


def _require_run(conn: sqlite3.Connection, run_id: str) -> sqlite3.Row:
    run = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if run is None:
        raise NotFoundError(f"run {run_id} not found", code="RUN_NOT_FOUND")
    return run


def _total(conn: sqlite3.Connection, run_id: str, stage: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(line_no), 0) FROM log_lines WHERE run_id = ? AND stage = ?",
        (run_id, stage),
    ).fetchone()
    return row[0]


def ingest_logs(conn: sqlite3.Connection, run_id: str, batch: LogBatch) -> LogBatchResult:
    # Parse every line first: one bad line rejects the whole batch, nothing is stored.
    parsed = []
    for offset, text in enumerate(batch.lines):
        match = LINE.match(text)
        if match is None:
            line_no = batch.first_line + offset
            raise InvalidInputError(
                f"line {line_no} is not '<ts> <LEVEL> [<component>] <message>'",
                code="INVALID_LOG_LINE",
            )
        parsed.append((batch.first_line + offset, match, text))

    with db.write_transaction(conn):
        _require_run(conn, run_id)
        total = _total(conn, run_id, batch.stage)
        if batch.first_line > total + 1:
            raise InvalidInputError(
                f"{batch.stage} has {total} lines; the next batch must start at {total + 1}"
                f" or earlier, not {batch.first_line}",
                code="LOG_GAP",
            )

        # Lines we already have must be identical (a retried batch).
        overlap = [(no, text) for no, _, text in parsed if no <= total]
        if overlap:
            stored = dict(
                conn.execute(
                    "SELECT line_no, text FROM log_lines"
                    " WHERE run_id = ? AND stage = ? AND line_no BETWEEN ? AND ?",
                    (run_id, batch.stage, overlap[0][0], overlap[-1][0]),
                ).fetchall()
            )
            for no, text in overlap:
                if stored.get(no) != text:
                    raise ConflictError(
                        f"{batch.stage} line {no} is already stored with other text",
                        code="LOG_CONFLICT",
                    )

        new = [
            (run_id, batch.stage, no, m["ts"], m["level"], m["component"], text)
            for no, m, text in parsed
            if no > total
        ]
        conn.executemany("INSERT INTO log_lines VALUES (?, ?, ?, ?, ?, ?, ?)", new)

    return LogBatchResult(
        stage=batch.stage,
        first_line=batch.first_line,
        received=len(batch.lines),
        stored=len(new),
        duplicate=not new,
        total_lines=total + len(new),
    )


def read_logs(
    conn: sqlite3.Connection, run_id: str, stage: str, from_line: int, to_line: int
) -> LogPage:
    _require_run(conn, run_id)
    rows = conn.execute(
        "SELECT line_no, ts, level, component, text FROM log_lines"
        " WHERE run_id = ? AND stage = ? AND line_no BETWEEN ? AND ? ORDER BY line_no",
        (run_id, stage, from_line, to_line),
    ).fetchall()
    lines = [LogLine.model_validate(dict(row)) for row in rows]
    return LogPage(
        run_id=run_id,
        stage=stage,
        total_lines=_total(conn, run_id, stage),
        from_line=from_line,
        to_line=lines[-1].line_no if lines else 0,
        lines=lines,
    )


def _like(text: str) -> str:
    """A LIKE pattern for 'contains text': % and _ in the text are literal, not wildcards."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def search_logs(
    conn: sqlite3.Connection,
    run_id: str,
    stage: str,
    from_line: int,
    to_line: int | None,
    levels: list[str],
    text: str | None,
    limit: int,
) -> LogPage:
    """Lines of one stage that have one of `levels` (if given) and contain `text`
    (if given, case-insensitive), the first `limit` of them from `from_line` on."""
    _require_run(conn, run_id)
    where, args = ["run_id = ?", "stage = ?"], [run_id, stage]
    if levels:
        where.append(f"level IN ({', '.join('?' * len(levels))})")
        args += levels
    if text:
        # SQLite LIKE ignores case for ASCII letters, which is what log lines use.
        where.append("text LIKE ? ESCAPE '\\'")
        args.append(_like(text))
    matches = " AND ".join(where)

    def count(extra: str = "", *extra_args) -> int:
        sql = f"SELECT COUNT(*) FROM log_lines WHERE {matches}{extra}"
        return conn.execute(sql, (*args, *extra_args)).fetchone()[0]

    last = to_line if to_line is not None else 2**62
    rows = conn.execute(
        f"SELECT line_no, ts, level, component, text FROM log_lines WHERE {matches}"
        " AND line_no BETWEEN ? AND ? ORDER BY line_no LIMIT ?",
        (*args, from_line, last, limit + 1),  # one extra row tells us if there is more
    ).fetchall()
    lines = [LogLine.model_validate(dict(row)) for row in rows[:limit]]
    more = len(rows) > limit
    return LogPage(
        run_id=run_id,
        stage=stage,
        total_lines=_total(conn, run_id, stage),
        from_line=from_line,
        to_line=lines[-1].line_no if lines else 0,
        lines=lines,
        matched_total=count(),
        matched_before=count(" AND line_no < ?", from_line),
        next_from=lines[-1].line_no + 1 if more else None,
    )


def run_context(conn: sqlite3.Connection, run_id: str) -> RunContext:
    run = _require_run(conn, run_id)
    events = conn.execute(
        "SELECT event_id, seq, stage, status, bytes_done, bytes_total, error_code, message,"
        " ts, received_at FROM events WHERE run_id = ? ORDER BY seq",
        (run_id,),
    ).fetchall()
    logs = {}
    for stage in STAGES:
        row = conn.execute(
            "SELECT COUNT(*) AS n, MAX(ts) AS last_ts FROM log_lines"
            " WHERE run_id = ? AND stage = ?",
            (run_id, stage),
        ).fetchone()
        logs[stage] = StageLogInfo(total_lines=row["n"], last_ts=row["last_ts"])
    return RunContext(
        run=Run.model_validate(dict(run)),
        events=[StoredEvent.model_validate(dict(e)) for e in events],
        logs=logs,
    )
