"""One investigation, end to end: fetch → extract → retrieve → generate → store.

Validation of the citations (step 5) and the Langfuse trace (step 6) plug in here later.
"""

import json
import logging
import sqlite3
import uuid
from typing import Literal

from pydantic import BaseModel, Field

from app import db
from app.extraction import extract
from app.knowledge import Knowledge, SearchResult
from app.llm import LLM, Investigation
from app.prompt import PROMPT_VERSION, SYSTEM, build_user_message
from app.telemetry_client import TelemetryClient
from shared.errors import AppError, NotFoundError

logger = logging.getLogger(__name__)


class AnalysisRequest(BaseModel):
    """What Cases sends when the operator clicks "Investigate"."""

    case_id: str = Field(min_length=1, max_length=64)
    run_id: str = Field(min_length=1, max_length=64)
    type: Literal["ALERT", "TICKET"]
    description: str = Field(min_length=1, max_length=2000)
    alert_code: str | None = Field(default=None, max_length=64)
    requester_team: str | None = Field(default=None, max_length=64)


class Memory(BaseModel):
    """What the incident memory contributed, kept with the analysis."""

    available: bool
    seen_before: bool = False
    past_cases: list[str] = []
    runbook_refs: list[str] = []


class Analysis(BaseModel):
    id: str
    case_id: str
    run_id: str
    status: str
    output: Investigation
    memory: Memory
    fingerprint: list[str]
    prompt_version: str
    model: str
    usage: dict
    created_at: str


def _search_memory(knowledge: Knowledge, request: AnalysisRequest, fingerprint: list[str]):
    """The memory helps but is not required: if RAGFlow is down, investigate without it."""
    description = " ".join(filter(None, [request.alert_code, request.description]))
    try:
        return knowledge.search(description, fingerprint)
    except AppError as exc:
        logger.warning("incident memory unavailable, continuing without it: %s", exc.message)
        return None


def run_investigation(
    request: AnalysisRequest,
    *,
    telemetry: TelemetryClient,
    knowledge: Knowledge,
    llm: LLM,
    conn: sqlite3.Connection,
    clock: db.Clock,
) -> Analysis:
    context = telemetry.context(request.run_id)
    logs = telemetry.all_logs(request.run_id, context)
    extraction = extract(logs)
    memory: SearchResult | None = _search_memory(knowledge, request, extraction.fingerprint)

    run = context.get("run", {})
    case = {
        "type": request.type,
        "description": request.description,
        "alert_code": request.alert_code,
        "requester_team": request.requester_team,
        "station_id": run.get("station_id"),
        "disk_id": run.get("disk_id"),
    }
    generation = llm.generate(SYSTEM, build_user_message(case, extraction, memory))

    analysis = Analysis(
        id=f"A-{uuid.uuid4().hex[:12]}",
        case_id=request.case_id,
        run_id=request.run_id,
        status="DONE",
        output=generation.output,
        memory=Memory(
            available=memory is not None,
            seen_before=bool(memory and memory.seen_before),
            past_cases=[h.case_id for h in memory.incidents] if memory else [],
            runbook_refs=[h.ref for h in memory.runbooks] if memory else [],
        ),
        fingerprint=extraction.fingerprint,
        prompt_version=PROMPT_VERSION,
        model=generation.model,
        usage=generation.usage,
        created_at=clock(),
    )
    _save(conn, analysis)
    return analysis


def _save(conn: sqlite3.Connection, a: Analysis) -> None:
    memory = a.memory.model_dump() | {"fingerprint": a.fingerprint}
    with db.write_transaction(conn):
        conn.execute(
            "INSERT INTO analyses (id, case_id, run_id, status, output, memory, prompt_version,"
            " model, usage, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                a.id,
                a.case_id,
                a.run_id,
                a.status,
                a.output.model_dump_json(),
                json.dumps(memory),
                a.prompt_version,
                a.model,
                json.dumps(a.usage),
                a.created_at,
            ),
        )


def get_analysis(conn: sqlite3.Connection, analysis_id: str) -> Analysis:
    row = conn.execute("SELECT * FROM analyses WHERE id = ?", (analysis_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"analysis {analysis_id} not found", code="ANALYSIS_NOT_FOUND")
    memory = json.loads(row["memory"])
    return Analysis(
        id=row["id"],
        case_id=row["case_id"],
        run_id=row["run_id"],
        status=row["status"],
        output=Investigation.model_validate_json(row["output"]),
        memory=Memory.model_validate(memory),
        fingerprint=memory.get("fingerprint", []),
        prompt_version=row["prompt_version"],
        model=row["model"],
        usage=json.loads(row["usage"]),
        created_at=row["created_at"],
    )
