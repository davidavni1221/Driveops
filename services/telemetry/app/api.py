"""Telemetry REST endpoints (spec §4)."""

import hmac
import sqlite3
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app import db
from app.events import ingest_event
from app.logs import ingest_logs, read_logs, run_context, search_logs
from app.models import (
    LEVELS,
    MAX_PAGE,
    EventIn,
    EventResult,
    Id,
    LogBatch,
    LogBatchResult,
    LogPage,
    Run,
    RunContext,
    RunCreate,
    Stage,
)
from shared.errors import (
    AppError,
    ConflictError,
    InvalidInputError,
    NotFoundError,
    UnauthorizedError,
)

router = APIRouter()


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    yield from db.connection(request.app.state.settings.db_path)


def get_clock(request: Request) -> db.Clock:
    return request.app.state.clock


class AuthNotConfiguredError(AppError):
    status_code = 503
    code = "AUTH_NOT_CONFIGURED"
    retryable = False  # retrying won't help until someone sets STATION_TOKEN


def require_station(request: Request) -> None:
    """Station API protection (spec §8): "Authorization: Bearer <STATION_TOKEN>"."""
    expected = request.app.state.settings.station_token
    if not expected:
        raise AuthNotConfiguredError("STATION_TOKEN is not configured on the server")
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    # compare_digest takes the same time for any wrong token, so timing reveals nothing.
    if scheme.lower() != "bearer" or not hmac.compare_digest(token.encode(), expected.encode()):
        raise UnauthorizedError("missing or wrong station token")


StationOnly = [Depends(require_station)]
Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
Clock = Annotated[db.Clock, Depends(get_clock)]


def _load_run(conn: sqlite3.Connection, run_id: str) -> Run:
    row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"run {run_id} not found", code="RUN_NOT_FOUND")
    return Run.model_validate(dict(row))


@router.post("/runs", status_code=201, dependencies=StationOnly)
def create_run(body: RunCreate, conn: Conn, clock: Clock, response: Response) -> Run:
    """Idempotent: the same run sent again → 200 with the existing run."""
    with db.write_transaction(conn):
        existing = conn.execute("SELECT * FROM runs WHERE run_id = ?", (body.run_id,)).fetchone()
        if existing is not None:
            if (existing["station_id"], existing["disk_id"]) != (body.station_id, body.disk_id):
                raise ConflictError(
                    f"run {body.run_id} already exists with other details", code="RUN_CONFLICT"
                )
            response.status_code = 200
            return Run.model_validate(dict(existing))

        station = conn.execute(
            "SELECT 1 FROM stations WHERE station_id = ?", (body.station_id,)
        ).fetchone()
        if station is None:
            raise InvalidInputError(f"unknown station {body.station_id}", code="UNKNOWN_STATION")

        conn.execute(
            "INSERT INTO runs (run_id, station_id, disk_id, created_at) VALUES (?, ?, ?, ?)",
            (body.run_id, body.station_id, body.disk_id, clock()),
        )
    return _load_run(conn, body.run_id)


@router.get("/runs")
def list_runs(conn: Conn, disk_id: Annotated[Id | None, Query()] = None) -> list[Run]:
    """Newest first. A ticket finds its run(s) by disk_id."""
    if disk_id is None:
        rows = conn.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT 100")
    else:
        rows = conn.execute(
            "SELECT * FROM runs WHERE disk_id = ? ORDER BY created_at DESC", (disk_id,)
        )
    return [Run.model_validate(dict(row)) for row in rows]


@router.get("/runs/{run_id}")
def get_run(run_id: str, conn: Conn) -> Run:
    return _load_run(conn, run_id)


@router.post("/runs/{run_id}/events", status_code=201, dependencies=StationOnly)
def post_event(
    run_id: str, body: EventIn, conn: Conn, clock: Clock, response: Response
) -> EventResult:
    """201 = new event stored · 200 = exact duplicate, nothing changed."""
    result = ingest_event(conn, run_id, body, clock())
    if result.duplicate:
        response.status_code = 200
    return result


@router.post("/runs/{run_id}/logs", status_code=201, dependencies=StationOnly)
def post_logs(run_id: str, body: LogBatch, conn: Conn, response: Response) -> LogBatchResult:
    """201 = new lines stored · 200 = the whole batch was already stored (a retry)."""
    result = ingest_logs(conn, run_id, body)
    if result.duplicate:
        response.status_code = 200
    return result


@router.get("/runs/{run_id}/logs")
def get_logs(
    run_id: str,
    stage: Stage,
    conn: Conn,
    from_line: Annotated[int, Query(alias="from", ge=1)] = 1,
    to_line: Annotated[int | None, Query(alias="to", ge=1)] = None,
    level: Annotated[str | None, Query(description="e.g. WARN,ERROR")] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 200,
) -> LogPage:
    """Numbered lines from..to (inclusive) of one stage, at most 2,000 per request.

    With level= and/or q= it is a search instead: the first `limit` matching lines
    from `from` on (and up to `to`, if given), each with its original line number."""
    if to_line is not None and to_line < from_line:
        raise InvalidInputError("'to' is before 'from'", code="INVALID_RANGE")
    if level is not None or q is not None:
        levels = [part.strip().upper() for part in (level or "").split(",") if part.strip()]
        unknown = [part for part in levels if part not in LEVELS]
        if unknown or (level is not None and not levels):
            raise InvalidInputError(
                f"level must be a comma-separated list of {', '.join(LEVELS)}",
                code="INVALID_LEVEL",
            )
        return search_logs(conn, run_id, stage, from_line, to_line, levels, q, limit)
    to_line = to_line if to_line is not None else from_line + 499
    if to_line - from_line + 1 > MAX_PAGE:
        raise InvalidInputError(f"at most {MAX_PAGE} lines per request", code="RANGE_TOO_LARGE")
    return read_logs(conn, run_id, stage, from_line, to_line)


@router.get("/runs/{run_id}/context")
def get_context(run_id: str, conn: Conn) -> RunContext:
    """The run, its events and how many log lines each stage has."""
    return run_context(conn, run_id)
