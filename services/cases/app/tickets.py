"""Tickets: open a case from a team's request and link it to the disk's run.

The run lookup happens BEFORE the database transaction: a slow Telemetry must not
hold Cases' write lock. If Telemetry is down, the ticket is still saved (a team's
request must never be lost) without a run, and linking is retried later.
"""

import sqlite3

from app import db
from app.cases import add_action, create_case, get_case
from app.models import CaseDetail, TicketCreate
from app.telemetry_client import TelemetryClient
from shared.errors import DependencyUnavailableError


def _lookup(telemetry: TelemetryClient, disk_id: str) -> tuple[dict | None, str]:
    """(newest run or None, a note for the history)."""
    try:
        runs = telemetry.find_runs(disk_id)
    except DependencyUnavailableError as exc:
        return None, f"run lookup failed: {exc.message}; will retry"
    if not runs:
        return None, f"no run found for disk {disk_id}; will retry"
    note = f"linked to run {runs[0]['run_id']}"
    if len(runs) > 1:
        note += f" (newest of {len(runs)} runs for this disk)"
    return runs[0], note


def open_ticket(
    conn: sqlite3.Connection, ticket: TicketCreate, telemetry: TelemetryClient, user: str, now: str
) -> CaseDetail:
    run, note = _lookup(telemetry, ticket.disk_id)
    with db.write_transaction(conn):
        case_id = create_case(
            conn,
            user=user,
            now=now,
            type="TICKET",
            disk_id=ticket.disk_id,
            requester_team=ticket.requester_team,
            description=ticket.description,
            run_id=run["run_id"] if run else None,
            station_id=run["station_id"] if run else None,
        )
        add_action(
            conn, case_id, "RUN_LINKED" if run else "RUN_LINK_PENDING", "system", now, note=note
        )
    return get_case(conn, case_id)


def retry_link(
    conn: sqlite3.Connection, case_id: int, telemetry: TelemetryClient, now: str
) -> None:
    """If a ticket has no run yet, try again. Quietly does nothing if it still can't."""
    row = conn.execute(
        "SELECT disk_id FROM cases WHERE case_id = ? AND type = 'TICKET' AND run_id IS NULL",
        (case_id,),
    ).fetchone()
    if row is None:
        return
    run, note = _lookup(telemetry, row["disk_id"])
    if run is None:
        return
    with db.write_transaction(conn):
        updated = conn.execute(
            "UPDATE cases SET run_id = ?, station_id = ?, updated_at = ?"
            " WHERE case_id = ? AND run_id IS NULL",
            (run["run_id"], run["station_id"], now, case_id),
        ).rowcount
        if updated:  # another request may have linked it meanwhile
            add_action(conn, case_id, "RUN_LINKED", "system", now, note=note)
