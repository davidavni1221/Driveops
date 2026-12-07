"""Event ingestion: idempotency, seq ordering, run state, and the outbox (spec §5).

Everything for one event happens in ONE transaction:
  1. store the event
  2. update the run (only if the event is newer than what the run already shows)
  3. if the event is FAILED, write an alert row to the outbox
Either all three are saved or none. So an alert can't get lost between "saved"
and "sent", and can't be sent for an event that was never saved.
"""

import json
import sqlite3

from app import db
from app.models import EventIn, EventResult, Run
from shared.errors import ConflictError, InvalidInputError, NotFoundError


def ingest_event(conn: sqlite3.Connection, run_id: str, event: EventIn, now: str) -> EventResult:
    if event.run_id != run_id:
        raise InvalidInputError("run_id in the body differs from the URL", code="RUN_ID_MISMATCH")
    payload = event.model_dump_json()

    with db.write_transaction(conn):
        run = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if run is None:
            raise NotFoundError(f"run {run_id} not found", code="RUN_NOT_FOUND")
        if event.station_id != run["station_id"]:
            raise InvalidInputError(
                f"run {run_id} belongs to station {run['station_id']}", code="STATION_MISMATCH"
            )

        # 1. Idempotency: the same event_id again.
        old = conn.execute(
            "SELECT payload FROM events WHERE event_id = ?", (event.event_id,)
        ).fetchone()
        if old is not None:
            if old["payload"] != payload:
                raise ConflictError(
                    f"event {event.event_id} already stored with other content",
                    code="EVENT_CONFLICT",
                )
            return EventResult(
                event_id=event.event_id, duplicate=True, applied=False, run=_run(run)
            )

        conn.execute(
            "INSERT INTO events (event_id, run_id, seq, stage, status, bytes_done, bytes_total,"
            " error_code, message, ts, payload, received_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event.event_id,
                run_id,
                event.seq,
                event.stage,
                event.status,
                event.progress.bytes_done,
                event.progress.bytes_total,
                event.error_code,
                event.message,
                event.ts.isoformat(),
                payload,
                now,
            ),
        )

        # 2. Run state. Any event proves the station is alive (last_report_at), but only
        #    a newer seq may change the state: a late, older event must not move it back.
        applied = event.seq > run["last_seq"]
        if applied:
            _apply(conn, run, event, now)
        else:
            conn.execute("UPDATE runs SET last_report_at = ? WHERE run_id = ?", (now, run_id))

        # 3. Outbox: a reported failure becomes an alert for Cases.
        if event.status == "FAILED":
            add_alert(
                conn,
                message_id=event.event_id,
                alert_code=event.error_code,
                run=run,
                stage=event.stage,
                message=event.message,
                now=now,
            )

        updated = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    return EventResult(event_id=event.event_id, duplicate=False, applied=applied, run=_run(updated))


def _apply(conn: sqlite3.Connection, run: sqlite3.Row, event: EventIn, now: str) -> None:
    done = event.progress.bytes_done
    # A new stage starts counting bytes from zero again; starting it counts as progress.
    progressed = event.stage != run["stage"] or done > run["bytes_done"]

    if event.status == "FAILED":
        status = "FAILED"
    elif event.stage == "PIPELINE" and event.status == "COMPLETED":
        status = "READY"
    else:
        status = "IN_PROGRESS"

    conn.execute(
        "UPDATE runs SET stage = ?, status = ?, last_seq = ?, bytes_done = ?, bytes_total = ?,"
        " last_report_at = ?,"
        " last_progress_at = CASE WHEN ? THEN ? ELSE last_progress_at END,"
        " last_progress_seq = CASE WHEN ? THEN ? ELSE last_progress_seq END"
        " WHERE run_id = ?",
        (
            event.stage,
            status,
            event.seq,
            done,
            event.progress.bytes_total,
            now,
            progressed,
            now,
            progressed,
            event.seq,
            run["run_id"],
        ),
    )


def add_alert(
    conn: sqlite3.Connection,
    *,
    message_id: str,
    alert_code: str,
    run: sqlite3.Row,
    stage: str,
    message: str,
    now: str,
    details: dict | None = None,
) -> None:
    """Write an alert to the outbox. Must be called inside the caller's transaction."""
    payload = {
        "message_id": message_id,
        "type": "ALERT",
        "alert_code": alert_code,
        "run_id": run["run_id"],
        "station_id": run["station_id"],
        "disk_id": run["disk_id"],
        "stage": stage,
        "message": message,
        "detected_at": now,
        "details": details or {},
    }
    conn.execute(
        "INSERT INTO outbox (message_id, payload, created_at) VALUES (?, ?, ?)",
        (message_id, json.dumps(payload), now),
    )


def _run(row: sqlite3.Row) -> Run:
    return Run.model_validate(dict(row))
