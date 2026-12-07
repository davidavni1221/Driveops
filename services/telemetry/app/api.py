"""Telemetry REST endpoints (spec §4)."""

import sqlite3
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app import db
from app.events import ingest_event
from app.models import EventIn, EventResult, Id, Run, RunCreate
from shared.errors import ConflictError, InvalidInputError, NotFoundError

router = APIRouter()


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    yield from db.connection(request.app.state.settings.db_path)


def get_clock(request: Request) -> db.Clock:
    return request.app.state.clock


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
Clock = Annotated[db.Clock, Depends(get_clock)]


def _load_run(conn: sqlite3.Connection, run_id: str) -> Run:
    row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"run {run_id} not found", code="RUN_NOT_FOUND")
    return Run.model_validate(dict(row))


@router.post("/runs", status_code=201)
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


@router.post("/runs/{run_id}/events", status_code=201)
def post_event(
    run_id: str, body: EventIn, conn: Conn, clock: Clock, response: Response
) -> EventResult:
    """201 = new event stored · 200 = exact duplicate, nothing changed."""
    result = ingest_event(conn, run_id, body, clock())
    if result.duplicate:
        response.status_code = 200
    return result
