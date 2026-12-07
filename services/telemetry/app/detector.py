"""Stall detector: an UPLOAD whose bytes stop growing (UPLOAD_NO_PROGRESS, spec §3, §5).

Nobody reports a stall, so the server must notice it. The rule:
- the run is IN_PROGRESS in stage UPLOAD,
- bytes_done has not grown for more than stall_seconds (server time),
- and no stall alert was sent yet since the last progress.
The station may still be reporting (retrying) or may be silent; the alert carries
both times so the operator can tell "destination not answering" from "station gone".

check_stalls() takes `now` as a parameter instead of reading the clock, so tests
can jump 61 seconds ahead without waiting. detector_loop() calls it every few seconds.
"""

import asyncio
import logging
import sqlite3
from datetime import datetime, timedelta

from app import db
from app.config import Settings
from app.events import add_alert

logger = logging.getLogger(__name__)


def _seconds_between(earlier: str, later: str) -> int:
    return int((datetime.fromisoformat(later) - datetime.fromisoformat(earlier)).total_seconds())


def check_stalls(conn: sqlite3.Connection, now: str, stall_seconds: float) -> list[str]:
    """Write a stall alert for every newly stalled upload. Returns their run_ids."""
    cutoff = (datetime.fromisoformat(now) - timedelta(seconds=stall_seconds)).isoformat(
        timespec="milliseconds"
    )
    alerted = []
    # One transaction, with the write lock taken first: if a progress event is being
    # stored right now, we wait for it and then see the new last_progress_at.
    with db.write_transaction(conn):
        stalled = conn.execute(
            "SELECT * FROM runs WHERE stage = 'UPLOAD' AND status = 'IN_PROGRESS'"
            " AND last_progress_at <= ?"
            " AND (stall_alert_progress_seq IS NULL"
            "      OR stall_alert_progress_seq != last_progress_seq)",
            (cutoff,),
        ).fetchall()
        for run in stalled:
            no_progress = _seconds_between(run["last_progress_at"], now)
            no_report = _seconds_between(run["last_report_at"], now)
            add_alert(
                conn,
                # Bound to the seq it was computed on (spec §5): unique per stall.
                message_id=f"stall-{run['run_id']}-{run['last_seq']}",
                alert_code="UPLOAD_NO_PROGRESS",
                run=run,
                stage="UPLOAD",
                message=f"no upload progress for {no_progress} s; last report {no_report} s ago",
                now=now,
                details={
                    "last_seq": run["last_seq"],
                    "bytes_done": run["bytes_done"],
                    "bytes_total": run["bytes_total"],
                    "last_progress_at": run["last_progress_at"],
                    "last_report_at": run["last_report_at"],
                },
            )
            conn.execute(
                "UPDATE runs SET stall_alert_progress_seq = last_progress_seq WHERE run_id = ?",
                (run["run_id"],),
            )
            alerted.append(run["run_id"])
            logger.warning(
                "upload stall detected",
                extra={"run_id": run["run_id"], "no_progress_s": no_progress},
            )
    return alerted


def _check_once(settings: Settings, clock: db.Clock) -> list[str]:
    conn = db.connect(settings.db_path)
    try:
        return check_stalls(conn, clock(), settings.stall_seconds)
    finally:
        conn.close()


async def detector_loop(settings: Settings, clock: db.Clock) -> None:
    """Runs for the life of the service. An error is logged, never fatal."""
    while True:
        try:
            # sqlite3 blocks; run it in a thread so the API stays responsive.
            await asyncio.to_thread(_check_once, settings, clock)
        except Exception:
            logger.exception("stall check failed")
        await asyncio.sleep(settings.stall_check_seconds)
