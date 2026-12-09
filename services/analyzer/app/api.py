"""Analyzer HTTP endpoints: investigations, and the incident memory (RAGFlow)."""

import sqlite3
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import db
from app.investigate import (
    Analysis,
    AnalysisRequest,
    get_analysis,
    list_analyses,
    run_investigation,
)
from app.knowledge import Incident, Knowledge, SearchResult

router = APIRouter()


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    yield from db.connection(request.app.state.settings.db_path)


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]


@router.post("/analyses", status_code=201)
def create_analysis(body: AnalysisRequest, request: Request, conn: Conn) -> Analysis:
    """Investigate one case. Takes up to ~25 s (the model call). Never changes the case."""
    state = request.app.state
    return run_investigation(
        body,
        telemetry=state.telemetry,
        knowledge=state.knowledge,
        llm=state.llm,
        conn=conn,
        clock=state.clock,
        langfuse=state.langfuse,
        settings=state.settings,
    )


@router.get("/analyses")
def read_analyses(
    conn: Conn, case_id: Annotated[str, Query(min_length=1, max_length=64)]
) -> list[Analysis]:
    """The investigations of one case, newest first (the case page shows the first)."""
    return list_analyses(conn, case_id)


@router.get("/analyses/{analysis_id}")
def read_analysis(analysis_id: str, conn: Conn) -> Analysis:
    return get_analysis(conn, analysis_id)


def _knowledge(request: Request) -> Knowledge:
    return request.app.state.knowledge


@router.post("/knowledge/seed")
def seed(request: Request) -> dict:
    """Load the runbooks and the past cases into RAGFlow. Running it again adds nothing."""
    return _knowledge(request).seed()


@router.post("/knowledge/incidents", status_code=202)
def add_incident(incident: Incident, request: Request):
    """Remember a resolved case. 202: stored, RAGFlow is parsing it. 200: already stored."""
    if _knowledge(request).add_incident(incident):
        return {"case_id": incident.case_id, "stored": True}
    return JSONResponse({"case_id": incident.case_id, "stored": False}, status_code=200)


@router.get("/knowledge/status")
def status(request: Request) -> dict:
    return _knowledge(request).status()


class SearchIn(BaseModel):
    description: str = Field(min_length=1, max_length=2000)
    fingerprint: list[str] = Field(default=[], max_length=200)


@router.post("/knowledge/search")
def search(body: SearchIn, request: Request) -> SearchResult:
    """What the investigation will see: top runbook sections and similar past cases."""
    return _knowledge(request).search(body.description, body.fingerprint)
