"""Cases REST endpoints (spec §4)."""

import sqlite3
from collections.abc import Iterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Request

from app import db
from app.cases import update_case
from app.models import (
    Case,
    CaseDetail,
    CasePatch,
    CaseType,
    CaseView,
    Id,
    Status,
    Team,
    TicketCreate,
)
from app.telemetry_client import TelemetryClient
from app.tickets import open_ticket, retry_link
from app.views import case_logs, case_view, list_cases

router = APIRouter()


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    yield from db.connection(request.app.state.settings.db_path)


def get_clock(request: Request) -> db.Clock:
    return request.app.state.clock


def get_user(x_demo_user: Annotated[str, Header()] = "operator") -> str:
    # TEMPORARY (step 1-5): who is acting. Step 6 replaces this with the login cookie,
    # before this branch is merged.
    return x_demo_user


def get_telemetry(request: Request) -> TelemetryClient:
    return request.app.state.telemetry


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
Telemetry = Annotated[TelemetryClient, Depends(get_telemetry)]
Clock = Annotated[db.Clock, Depends(get_clock)]
User = Annotated[str, Depends(get_user)]


@router.post("/cases", status_code=201)
def create_ticket(
    body: TicketCreate, conn: Conn, clock: Clock, user: User, telemetry: Telemetry
) -> CaseDetail:
    """Open a ticket. Saved even when Telemetry is down (then without a run)."""
    return open_ticket(conn, body, telemetry, user, clock())


@router.get("/cases")
def queue(
    conn: Conn,
    type: CaseType | None = None,
    status: Status | None = None,
    station_id: Id | None = None,
    owner_team: Team | Literal["UNASSIGNED"] | None = None,
) -> list[Case]:
    """The case queue (FR4), newest activity first."""
    filters = {"type": type, "status": status, "station_id": station_id, "owner_team": owner_team}
    return list_cases(conn, filters)


@router.get("/cases/{case_id}")
def read_case(case_id: int, conn: Conn, clock: Clock, telemetry: Telemetry) -> CaseView:
    """The case page: case + history + run data (or run_data="unavailable")."""
    retry_link(conn, case_id, telemetry, clock())
    return case_view(conn, case_id, telemetry)


@router.get("/cases/{case_id}/logs")
def read_case_logs(
    case_id: int,
    conn: Conn,
    telemetry: Telemetry,
    stage: Literal["COPY", "UPLOAD", "PIPELINE"],
    from_line: Annotated[int, Query(alias="from", ge=1)] = 1,
    to_line: Annotated[int | None, Query(alias="to", ge=1)] = None,
) -> dict:
    """The log viewer: numbered lines of the case's run, read from Telemetry."""
    return case_logs(conn, case_id, telemetry, stage, from_line, to_line)


@router.patch("/cases/{case_id}")
def patch_case(case_id: int, body: CasePatch, conn: Conn, clock: Clock, user: User) -> CaseDetail:
    """Investigate, assign, reassign, add a note or resolve. Illegal moves → 409."""
    return update_case(conn, case_id, body, user, clock())
