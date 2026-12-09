"""One investigation, end to end: fetch → extract → retrieve → generate → validate → store.

Every step is a span in the investigation's Langfuse trace.
"""

import json
import logging
import sqlite3
import uuid
from typing import Literal

from langfuse import Langfuse
from pydantic import BaseModel, Field

from app import db
from app.config import Settings
from app.extraction import Extraction, extract
from app.knowledge import Knowledge, SearchResult
from app.llm import LLM, Generation, Investigation
from app.prompt import PROMPT_VERSION, SYSTEM, build_user_message
from app.telemetry_client import TelemetryClient
from app.tracing import cost
from app.validation import feedback, validate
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
    # VALIDATED: every citation checked out (on the first or second try).
    # REJECTED: the second answer still had problems; kept for the record, not shown as fact.
    status: Literal["VALIDATED", "REJECTED"]
    attempts: int
    problems: list[str]
    output: Investigation
    memory: Memory
    fingerprint: list[str]
    prompt_version: str
    model: str
    usage: dict
    # The Langfuse trace of this investigation; None when tracing is off.
    trace_id: str | None = None
    created_at: str


def _search_memory(knowledge: Knowledge, request: AnalysisRequest, fingerprint: list[str]):
    """The memory helps but is not required: if RAGFlow is down, investigate without it."""
    description = " ".join(filter(None, [request.alert_code, request.description]))
    try:
        return knowledge.search(description, fingerprint)
    except AppError as exc:
        logger.warning("incident memory unavailable, continuing without it: %s", exc.message)
        return None


class Investigator:
    """Runs one investigation inside one Langfuse trace (`trace` is its root span)."""

    def __init__(self, trace, telemetry, knowledge, llm: LLM, settings: Settings):
        self.trace = trace
        self.telemetry = telemetry
        self.knowledge = knowledge
        self.llm = llm
        self.settings = settings

    def span(self, name: str, **kwargs):
        return self.trace.start_as_current_observation(name=name, **kwargs)

    def fetch(self, run_id: str) -> tuple[dict, dict[str, list[str]]]:
        with self.span("fetch", input={"run_id": run_id}) as span:
            context = self.telemetry.context(run_id)
            logs = self.telemetry.all_logs(run_id, context)
            span.update(output={stage: len(lines) for stage, lines in logs.items()})
        return context, logs

    def extract(self, logs: dict[str, list[str]]) -> Extraction:
        with self.span("extract") as span:
            extraction = extract(logs)
            span.update(
                output={
                    "total_lines": extraction.total_lines,
                    "excerpt_lines": len(extraction.excerpts),
                    "fingerprint": extraction.fingerprint,
                }
            )
        return extraction

    def retrieve(self, request: AnalysisRequest, fingerprint: list[str]) -> SearchResult | None:
        with self.span("retrieve", as_type="retriever") as span:
            memory = _search_memory(self.knowledge, request, fingerprint)
            if memory is None:
                span.update(output={"available": False}, level="WARNING")
            else:
                span.update(
                    output={
                        "available": True,
                        "runbooks": [h.ref for h in memory.runbooks],
                        "past_cases": [
                            {"id": h.case_id, "overlap": h.fingerprint_overlap}
                            for h in memory.incidents
                        ],
                        "seen_before": memory.seen_before,
                    }
                )
        return memory

    def generate(self, attempt: int, message: str) -> Generation:
        with self.span(
            "generate",
            as_type="generation",
            model=self.settings.llm_model,
            input=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": message}],
            metadata={"attempt": attempt, "effort": self.settings.llm_effort},
            version=PROMPT_VERSION,
        ) as span:
            try:
                generation = self.llm.generate(SYSTEM, message)
            except AppError as exc:
                span.update(level="ERROR", status_message=exc.message)
                raise
            span.update(
                output=generation.output.model_dump(),
                model=generation.model,
                usage_details={
                    "input": generation.usage.get("input_tokens", 0),
                    "output": generation.usage.get("output_tokens", 0),
                },
                cost_details=cost(generation.usage, self.settings),
            )
        return generation

    def validate(self, attempt: int, answer: Investigation, extraction, memory) -> list[str]:
        refs = {h.ref for h in memory.runbooks} if memory else set()
        cases = {h.case_id for h in memory.incidents} if memory else set()
        with self.span("validate", as_type="evaluator", metadata={"attempt": attempt}) as span:
            problems = validate(answer, extraction, refs, cases)
            span.update(
                output={"valid": not problems, "problems": problems},
                level="WARNING" if problems else "DEFAULT",
            )
        return problems


def run_investigation(
    request: AnalysisRequest,
    *,
    telemetry: TelemetryClient,
    knowledge: Knowledge,
    llm: LLM,
    conn: sqlite3.Connection,
    clock: db.Clock,
    langfuse: Langfuse,
    settings: Settings,
) -> Analysis:
    with langfuse.start_as_current_observation(
        name="investigation",
        input=request.model_dump(),
        metadata={"case_id": request.case_id, "run_id": request.run_id},
        version=PROMPT_VERSION,
    ) as trace:
        steps = Investigator(trace, telemetry, knowledge, llm, settings)
        try:
            context, logs = steps.fetch(request.run_id)
            extraction = steps.extract(logs)
            memory = steps.retrieve(request, extraction.fingerprint)

            run = context.get("run", {})
            case = {
                "type": request.type,
                "description": request.description,
                "alert_code": request.alert_code,
                "requester_team": request.requester_team,
                "station_id": run.get("station_id"),
                "disk_id": run.get("disk_id"),
            }
            user = build_user_message(case, extraction, memory)

            generation = steps.generate(1, user)
            usage = dict(generation.usage)
            attempts = 1
            problems = steps.validate(1, generation.output, extraction, memory)
            if problems:
                logger.info("answer rejected, retrying once: %s", problems)
                generation = steps.generate(2, user + feedback(problems))
                usage = {k: round(usage.get(k, 0) + v, 2) for k, v in generation.usage.items()}
                attempts = 2
                problems = steps.validate(2, generation.output, extraction, memory)
        except AppError as exc:
            trace.update(level="ERROR", status_message=f"{exc.code}: {exc.message}")
            raise
        usage["cost_usd"] = cost(usage, settings)["total"]

        analysis = Analysis(
            id=f"A-{uuid.uuid4().hex[:12]}",
            case_id=request.case_id,
            run_id=request.run_id,
            status="REJECTED" if problems else "VALIDATED",
            attempts=attempts,
            problems=problems,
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
            usage=usage,
            trace_id=langfuse.get_current_trace_id(),
            created_at=clock(),
        )
        trace.update(
            output={
                "analysis_id": analysis.id,
                "status": analysis.status,
                "attempts": analysis.attempts,
                "failed_stage": analysis.output.failed_stage,
                "seen_before": analysis.memory.seen_before,
            },
            level="WARNING" if problems else "DEFAULT",
        )
    _save(conn, analysis)
    return analysis


def _save(conn: sqlite3.Connection, a: Analysis) -> None:
    memory = a.memory.model_dump() | {"fingerprint": a.fingerprint}
    with db.write_transaction(conn):
        conn.execute(
            "INSERT INTO analyses (id, case_id, run_id, status, attempts, problems, output,"
            " memory, prompt_version, model, usage, trace_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                a.id,
                a.case_id,
                a.run_id,
                a.status,
                a.attempts,
                json.dumps(a.problems),
                a.output.model_dump_json(),
                json.dumps(memory),
                a.prompt_version,
                a.model,
                json.dumps(a.usage),
                a.trace_id,
                a.created_at,
            ),
        )


def list_analyses(conn: sqlite3.Connection, case_id: str, limit: int = 20) -> list[Analysis]:
    """The investigations of one case, newest first."""
    rows = conn.execute(
        "SELECT * FROM analyses WHERE case_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (case_id, limit),
    ).fetchall()
    return [_from_row(row) for row in rows]


def get_analysis(conn: sqlite3.Connection, analysis_id: str) -> Analysis:
    row = conn.execute("SELECT * FROM analyses WHERE id = ?", (analysis_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"analysis {analysis_id} not found", code="ANALYSIS_NOT_FOUND")
    return _from_row(row)


def _from_row(row: sqlite3.Row) -> Analysis:
    memory = json.loads(row["memory"])
    return Analysis(
        id=row["id"],
        case_id=row["case_id"],
        run_id=row["run_id"],
        status=row["status"],
        attempts=row["attempts"],
        problems=json.loads(row["problems"]),
        output=Investigation.model_validate_json(row["output"]),
        memory=Memory.model_validate(memory),
        fingerprint=memory.get("fingerprint", []),
        prompt_version=row["prompt_version"],
        model=row["model"],
        usage=json.loads(row["usage"]),
        trace_id=row["trace_id"],
        created_at=row["created_at"],
    )
