"""The AI side of a case: ask the Analyzer to investigate, and teach the memory.

- Investigate (FR6): the Analyzer reads the run's logs and answers with cited lines.
  It never changes the case; only a line is added to the history (who asked, when,
  and what came back).
- Remember: when a case is resolved, its cause, fix and owner team go into the
  incident memory, with the fault fingerprint of the case's latest valid
  investigation. The next case with the same fault will find it ("seen before").
  The case stays resolved even if the memory is down; remembering can be retried.
"""

import sqlite3

from app import db
from app.analyzer_client import AnalyzerClient
from app.cases import add_action, get_case
from app.models import CaseDetail, RememberIn
from shared.errors import ConflictError, InvalidInputError


def _request(case: CaseDetail) -> dict:
    return {
        "case_id": str(case.case_id),
        "run_id": case.run_id,
        "type": case.type,
        # An alert may come without a message; its code says enough.
        "description": case.description or f"{case.error_code} on {case.disk_id}",
        "alert_code": case.error_code,
        "requester_team": case.requester_team,
    }


def investigate_case(
    conn: sqlite3.Connection, case_id: int, analyzer: AnalyzerClient, user: str, now: str
) -> dict:
    case = get_case(conn, case_id)
    if not case.run_id:
        raise ConflictError(
            f"case {case_id} has no run yet, so there are no logs to read", code="NO_RUN_LINKED"
        )
    analysis = analyzer.investigate(_request(case))  # up to 30 s; no transaction open

    output = analysis["output"]
    note = (
        f"{analysis['id']} {analysis['status']}: failed stage {output['failed_stage']}, "
        f"suggested owner {output['suggested_owner']['team']}"
    )
    with db.write_transaction(conn):
        add_action(conn, case_id, "AI_INVESTIGATION", user, now, note=note)
    return analysis


def case_analyses(conn: sqlite3.Connection, case_id: int, analyzer: AnalyzerClient) -> list:
    get_case(conn, case_id)  # 404 if the case does not exist
    return analyzer.analyses(str(case_id))


def remember_case(
    conn: sqlite3.Connection,
    case_id: int,
    body: RememberIn,
    analyzer: AnalyzerClient,
    user: str,
    now: str,
) -> dict:
    case = get_case(conn, case_id)
    if case.status != "RESOLVED":
        raise ConflictError("only a resolved case can be remembered", code="NOT_RESOLVED")
    owner = body.owner_team or case.owner_team
    if owner is None:
        raise InvalidInputError("say which team owned the cause", code="OWNER_REQUIRED")

    valid = [a for a in analyzer.analyses(str(case_id)) if a["status"] == "VALIDATED"]
    resolved = [a.at for a in case.actions if a.to_status == "RESOLVED"]
    incident = {
        "case_id": f"C-{case_id}",
        "type": case.type,
        "description": case.description or f"{case.error_code} on {case.disk_id}",
        "station_id": case.station_id,
        "disk_id": case.disk_id,
        "alert_code": case.error_code,
        "requester_team": case.requester_team,
        "failed_stage": body.failed_stage,
        "owner_team": owner,
        "cause": body.cause,
        "fix": body.fix,
        # Same fingerprint as the investigation: the next run of this fault matches it.
        "fingerprint": valid[0]["fingerprint"] if valid else [],
        "resolved_at": resolved[-1] if resolved else now,
    }
    stored = analyzer.remember(incident)["stored"]

    note = f"{incident['case_id']}: {body.cause} / fix: {body.fix}"
    with db.write_transaction(conn):
        add_action(
            conn,
            case_id,
            "REMEMBERED" if stored else "ALREADY_REMEMBERED",
            user,
            now,
            owner_team=owner,
            note=note,
        )
    return {
        "incident_id": incident["case_id"],
        "stored": stored,
        "fingerprint_from": valid[0]["id"] if valid else None,
    }
