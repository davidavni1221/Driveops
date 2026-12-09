"""Analyzer HTTP endpoints. For now: the incident memory (RAGFlow)."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.knowledge import Incident, Knowledge, SearchResult

router = APIRouter()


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
