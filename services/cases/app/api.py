"""Cases REST endpoints (spec §4), the demo login and the simulator panel proxy."""

import sqlite3
from collections.abc import Iterator
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import db
from app.ai import case_analyses, investigate_case, remember_case
from app.analyzer_client import AnalyzerClient
from app.auth import (
    COOKIE,
    SESSION_SECONDS,
    AuthNotConfiguredError,
    check_password,
    current_user,
    make_session,
    now_of,
    user_or_station,
)
from app.cases import update_case
from app.models import (
    Case,
    CaseDetail,
    CasePatch,
    CaseType,
    CaseView,
    Id,
    RememberIn,
    Status,
    Team,
    TicketCreate,
)
from app.simulator_client import SimulatorClient
from app.telemetry_client import TelemetryClient
from app.tickets import open_ticket, retry_link
from app.views import case_logs, case_view, list_cases
from shared.errors import UnauthorizedError

router = APIRouter()


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    yield from db.connection(request.app.state.settings.db_path)


def get_clock(request: Request) -> db.Clock:
    return request.app.state.clock


def get_telemetry(request: Request) -> TelemetryClient:
    return request.app.state.telemetry


def get_simulator(request: Request) -> SimulatorClient:
    return request.app.state.simulator


def get_analyzer(request: Request) -> AnalyzerClient:
    return request.app.state.analyzer


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
Telemetry = Annotated[TelemetryClient, Depends(get_telemetry)]
Simulator = Annotated[SimulatorClient, Depends(get_simulator)]
Analyzer = Annotated[AnalyzerClient, Depends(get_analyzer)]
Clock = Annotated[db.Clock, Depends(get_clock)]
User = Annotated[str, Depends(current_user)]
UserOrStation = Annotated[str, Depends(user_or_station)]


# --- demo login (spec §8) ---------------------------------------------------------


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=200)


@router.post("/auth/login")
def login(body: Login, request: Request, response: Response) -> dict:
    """Check the user against DEMO_USERS and set the signed session cookie."""
    settings = request.app.state.settings
    if not settings.session_secret or not settings.users:
        raise AuthNotConfiguredError("DEMO_USERS / SESSION_SECRET are not configured")
    if not check_password(settings.users, body.username, body.password):
        raise UnauthorizedError("wrong user name or password", code="INVALID_LOGIN")
    response.set_cookie(
        COOKIE,
        make_session(body.username, now_of(request), settings.session_secret),
        max_age=SESSION_SECONDS,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    return {"user": body.username}


@router.post("/auth/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(COOKIE)
    return {"user": None}


@router.get("/auth/me")
def me(user: User) -> dict:
    return {"user": user}


# --- cases ------------------------------------------------------------------------


@router.post("/cases", status_code=201)
def create_ticket(
    body: TicketCreate, conn: Conn, clock: Clock, user: UserOrStation, telemetry: Telemetry
) -> CaseDetail:
    """Open a ticket: a logged-in user, or the simulator with the station token.
    Saved even when Telemetry is down (then without a run)."""
    return open_ticket(conn, body, telemetry, user, clock())


@router.get("/cases")
def queue(
    conn: Conn,
    _user: User,
    type: CaseType | None = None,
    status: Annotated[list[Status] | None, Query()] = None,
    station_id: Id | None = None,
    owner_team: Team | Literal["UNASSIGNED"] | None = None,
) -> list[Case]:
    """The case queue (FR4), newest activity first.
    status may repeat: ?status=OPEN&status=INVESTIGATING matches either."""
    filters = {"type": type, "status": status, "station_id": station_id, "owner_team": owner_team}
    return list_cases(conn, filters)


@router.get("/cases/{case_id}")
def read_case(
    case_id: int, conn: Conn, clock: Clock, telemetry: Telemetry, _user: User
) -> CaseView:
    """The case page: case + history + run data (or run_data="unavailable")."""
    retry_link(conn, case_id, telemetry, clock())
    return case_view(conn, case_id, telemetry)


@router.get("/cases/{case_id}/logs")
def read_case_logs(
    case_id: int,
    conn: Conn,
    telemetry: Telemetry,
    _user: User,
    stage: Literal["UPLOAD", "PIPELINE"],
    from_line: Annotated[int, Query(alias="from", ge=1)] = 1,
    to_line: Annotated[int | None, Query(alias="to", ge=1)] = None,
    level: Annotated[str | None, Query(max_length=40, description="e.g. WARN,ERROR")] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    limit: Annotated[int | None, Query(ge=1, le=2000)] = None,
) -> dict:
    """The log viewer: numbered lines of the case's run, read from Telemetry.
    With level= and/or q= it is a search over the whole stage log (Telemetry checks level)."""
    search = {"level": level, "q": q, "limit": limit}
    return case_logs(conn, case_id, telemetry, stage, from_line, to_line, search)


@router.patch("/cases/{case_id}")
def patch_case(case_id: int, body: CasePatch, conn: Conn, clock: Clock, user: User) -> CaseDetail:
    """Investigate, assign, reassign, add a note or resolve. Illegal moves → 409."""
    return update_case(conn, case_id, body, user, clock())


# --- AI investigation and the incident memory ---------------------------------------


@router.post("/cases/{case_id}/investigate")
def investigate(case_id: int, conn: Conn, clock: Clock, analyzer: Analyzer, user: User) -> dict:
    """Ask the Analyzer to investigate (up to ~50 s). The case itself does not change."""
    return investigate_case(conn, case_id, analyzer, user, clock())


@router.get("/cases/{case_id}/analyses")
def analyses(case_id: int, conn: Conn, analyzer: Analyzer, _user: User) -> list[dict]:
    """The case's investigations, newest first."""
    return case_analyses(conn, case_id, analyzer)


@router.post("/cases/{case_id}/remember")
def remember(
    case_id: int, body: RememberIn, conn: Conn, clock: Clock, analyzer: Analyzer, user: User
) -> dict:
    """After resolving: put the cause, fix and owner into the incident memory."""
    return remember_case(conn, case_id, body, analyzer, user, clock())


# --- simulator panel: Cases forwards to the internal simulator ----------------------

ScenarioName = Annotated[str, Path(pattern=r"^[a-z0-9_]+$")]
RunId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]+$")]


def _forward(simulator: SimulatorClient, method: str, path: str, body=None) -> JSONResponse:
    status, data = simulator.forward(method, path, body)
    return JSONResponse(data, status_code=status)


@router.get("/simulator/scenarios")
def sim_scenarios(simulator: Simulator, _user: User) -> JSONResponse:
    return _forward(simulator, "GET", "/scenarios")


@router.post("/simulator/scenarios/{name}/start")
def sim_start(
    name: ScenarioName,
    simulator: Simulator,
    _user: User,
    body: Annotated[dict | None, Body()] = None,
) -> JSONResponse:
    """The simulator checks the body itself; its 404/409/422 come back unchanged."""
    return _forward(simulator, "POST", f"/scenarios/{name}/start", body)


@router.get("/simulator/simulations")
def sim_list(simulator: Simulator, _user: User) -> JSONResponse:
    return _forward(simulator, "GET", "/simulations")


@router.post("/simulator/simulations/{run_id}/duplicate")
def sim_duplicate(run_id: RunId, simulator: Simulator, _user: User) -> JSONResponse:
    return _forward(simulator, "POST", f"/simulations/{run_id}/duplicate")
