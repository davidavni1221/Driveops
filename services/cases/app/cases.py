"""Case rules: the status flow (spec §3) and the history of every action (FR5).

    OPEN ──► INVESTIGATING ──► ASSIGNED ──► RESOLVED
                   └──────────────────────► RESOLVED
    RESOLVED ──► OPEN   only when the same alert comes back (step 3), never by hand

- ASSIGNED needs an owner team; RESOLVED needs a note.
- While ASSIGNED, the owner can be changed (reassign).
- A note alone can be added in any status.
"""

import json
import sqlite3

from app import db
from app.models import Case, CaseAction, CaseDetail, CasePatch
from shared.errors import ConflictError, InvalidInputError, NotFoundError

# The moves an operator may make. RESOLVED → OPEN is not here: only an alert reopens.
TRANSITIONS: dict[str, set[str]] = {
    "OPEN": {"INVESTIGATING"},
    "INVESTIGATING": {"ASSIGNED", "RESOLVED"},
    "ASSIGNED": {"RESOLVED"},
    "RESOLVED": set(),
}


def check_patch(current: str, patch: CasePatch) -> None:
    """Raise if the patch is not allowed from the current status. Pure: no database."""
    if patch.status is not None:
        if patch.status not in TRANSITIONS[current]:
            raise ConflictError(
                f"cannot move a case from {current} to {patch.status}", code="ILLEGAL_TRANSITION"
            )
        if patch.status == "ASSIGNED" and patch.owner_team is None:
            raise InvalidInputError("assigning needs owner_team", code="OWNER_REQUIRED")
        if patch.status == "RESOLVED" and patch.note is None:
            raise InvalidInputError("resolving needs a note", code="NOTE_REQUIRED")
    if patch.owner_team is not None:
        target = patch.status or current
        if target != "ASSIGNED":
            raise ConflictError(
                "owner_team can be set only when assigning or while ASSIGNED",
                code="ILLEGAL_TRANSITION",
            )


def create_case(conn: sqlite3.Connection, *, user: str, now: str, **fields) -> int:
    """Insert a new OPEN case and its OPENED action. Call inside a transaction."""
    fields = {"details": "{}", **fields}
    if isinstance(fields["details"], dict):
        fields["details"] = json.dumps(fields["details"])
    columns = ", ".join([*fields, "opened_at", "updated_at"])
    marks = ", ".join("?" * (len(fields) + 2))
    cursor = conn.execute(
        f"INSERT INTO cases ({columns}) VALUES ({marks})", (*fields.values(), now, now)
    )
    case_id = cursor.lastrowid
    add_action(conn, case_id, "OPENED", user, now, to_status="OPEN")
    return case_id


def add_action(
    conn: sqlite3.Connection,
    case_id: int,
    action_type: str,
    user: str,
    now: str,
    *,
    from_status: str | None = None,
    to_status: str | None = None,
    owner_team: str | None = None,
    note: str = "",
) -> None:
    conn.execute(
        "INSERT INTO case_actions (case_id, type, user, from_status, to_status, owner_team,"
        " note, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (case_id, action_type, user, from_status, to_status, owner_team, note, now),
    )


def update_case(
    conn: sqlite3.Connection, case_id: int, patch: CasePatch, user: str, now: str
) -> CaseDetail:
    with db.write_transaction(conn):
        row = _row(conn, case_id)
        current = row["status"]
        check_patch(current, patch)

        if patch.status is not None:
            changes = {"status": patch.status}
            if patch.status == "ASSIGNED":
                changes["owner_team"] = patch.owner_team
            _update(conn, case_id, changes, now)
            add_action(
                conn,
                case_id,
                "ASSIGNED" if patch.status == "ASSIGNED" else "STATUS_CHANGED",
                user,
                now,
                from_status=current,
                to_status=patch.status,
                owner_team=patch.owner_team,
                note=patch.note or "",
            )
        elif patch.owner_team is not None:  # reassign while ASSIGNED
            _update(conn, case_id, {"owner_team": patch.owner_team}, now)
            add_action(
                conn,
                case_id,
                "REASSIGNED",
                user,
                now,
                owner_team=patch.owner_team,
                note=patch.note or "",
            )
        else:  # a note only
            _update(conn, case_id, {}, now)
            add_action(conn, case_id, "NOTE", user, now, note=patch.note)
    return get_case(conn, case_id)


def get_case(conn: sqlite3.Connection, case_id: int) -> CaseDetail:
    row = _row(conn, case_id)
    actions = conn.execute(
        "SELECT * FROM case_actions WHERE case_id = ? ORDER BY action_id", (case_id,)
    ).fetchall()
    return CaseDetail(
        **_case(row).model_dump(),
        actions=[CaseAction.model_validate(dict(a)) for a in actions],
    )


def _row(conn: sqlite3.Connection, case_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"case {case_id} not found", code="CASE_NOT_FOUND")
    return row


def _case(row: sqlite3.Row) -> Case:
    return Case.model_validate({**dict(row), "details": json.loads(row["details"])})


def _update(conn: sqlite3.Connection, case_id: int, changes: dict, now: str) -> None:
    # Column names come from this module only, never from the request.
    sets = ", ".join(f"{column} = ?" for column in [*changes, "updated_at"])
    conn.execute(f"UPDATE cases SET {sets} WHERE case_id = ?", (*changes.values(), now, case_id))
