"""Cases REST endpoints (spec §4)."""

import sqlite3
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request

from app import db
from app.cases import get_case, update_case
from app.models import CaseDetail, CasePatch, TicketCreate
from app.telemetry_client import TelemetryClient
from app.tickets import open_ticket, retry_link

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


@router.get("/cases/{case_id}")
def read_case(case_id: int, conn: Conn, clock: Clock, telemetry: Telemetry) -> CaseDetail:
    retry_link(conn, case_id, telemetry, clock())
    return get_case(conn, case_id)


@router.patch("/cases/{case_id}")
def patch_case(case_id: int, body: CasePatch, conn: Conn, clock: Clock, user: User) -> CaseDetail:
    """Investigate, assign, reassign, add a note or resolve. Illegal moves → 409."""
    return update_case(conn, case_id, body, user, clock())
