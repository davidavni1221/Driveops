"""Read side for the UI: the case queue, the case page and the log viewer.

Telemetry is not reachable from outside (spec §8: only Cases is exposed), so the UI
reads run data and logs through Cases. When Telemetry is down, the case page still
works and says "unavailable"; it never shows an empty run as if nothing happened.
"""

import sqlite3

from app.cases import _case, get_case
from app.models import Case, CaseView
from app.telemetry_client import TelemetryClient
from shared.errors import DependencyUnavailableError, NotFoundError


def list_cases(conn: sqlite3.Connection, filters: dict, limit: int = 200) -> list[Case]:
    """Newest activity first. Filters: column → value; owner_team None = unassigned."""
    where, params = [], []
    for column, value in filters.items():
        if column == "owner_team" and value == "UNASSIGNED":
            where.append("owner_team IS NULL")
        elif isinstance(value, list):  # several allowed values, e.g. the open statuses
            if value:
                where.append(f"{column} IN ({', '.join('?' * len(value))})")
                params.extend(value)
        elif value is not None:
            # Column names come from the API's fixed parameters, never from user text.
            where.append(f"{column} = ?")
            params.append(value)
    sql = "SELECT * FROM cases"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY updated_at DESC, case_id DESC LIMIT ?"
    return [_case(row) for row in conn.execute(sql, (*params, limit))]


def case_view(conn: sqlite3.Connection, case_id: int, telemetry: TelemetryClient) -> CaseView:
    case = get_case(conn, case_id)
    run_data, run_context = "no_run", None
    if case.run_id:
        try:
            run_context = telemetry.context(case.run_id)
            run_data = "ok"
        except NotFoundError:
            run_data = "not_found"
        except DependencyUnavailableError:
            run_data = "unavailable"
    return CaseView(**case.model_dump(), run_data=run_data, run_context=run_context)


def case_logs(
    conn: sqlite3.Connection,
    case_id: int,
    telemetry: TelemetryClient,
    stage: str,
    from_line: int,
    to_line: int | None,
    search: dict | None = None,
) -> dict:
    case = get_case(conn, case_id)
    if not case.run_id:
        raise NotFoundError(f"case {case_id} has no run yet", code="NO_RUN_LINKED")
    # Telemetry down → DependencyUnavailableError → 503: the log viewer says so.
    return telemetry.logs(case.run_id, stage, from_line, to_line, search)
