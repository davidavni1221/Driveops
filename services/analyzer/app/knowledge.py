"""The incident memory: runbooks and past resolved cases, stored and searched in RAGFlow.

Two datasets:
- runbooks: one small document per runbook section, so a search returns a whole section
  and the AI can cite it by a stable id such as "upload#bad-sectors-and-read-retries".
- incidents: one small document per resolved case: what was reported, the cause, the fix,
  the owner team and the fault fingerprint (from extraction.py).

RAGFlow finds candidates by wording and meaning. Then we re-rank past cases by how much
their fingerprint overlaps the new one, because two faults can read alike in plain words
yet leave different traces in the logs (a full staging disk vs. a full pipeline volume).
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field

from app.config import Settings
from app.ragflow import RagflowClient

KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent / "knowledge"
RUNBOOKS_DIR = KNOWLEDGE_DIR / "runbooks"
HISTORY_FILE = KNOWLEDGE_DIR / "history.jsonl"

# Same vehicle firmware/schema on most runs: they say nothing about the fault itself.
NEUTRAL_PREFIXES = ("firmware:", "schema:")
# Fingerprint overlap from which a past case counts as "seen before".
SEEN_BEFORE = 0.6
# How many incident candidates to ask RAGFlow for before re-ranking.
CANDIDATES = 10

RUNBOOK_HEADER = re.compile(r"^Runbook section (\S+): ", re.M)
CASE_HEADER = re.compile(r"^# Past case (\S+):", re.M)
FINGERPRINT_LINE = re.compile(r"^Fingerprint: (.*)$", re.M)


# --- documents ---------------------------------------------------------------------


@dataclass(frozen=True)
class Document:
    name: str
    text: str
    meta: dict = field(default_factory=dict)


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def runbook_documents(directory: Path = RUNBOOKS_DIR) -> list[Document]:
    """Split each runbook on its "## " headings: one document per section."""
    documents = []
    for path in sorted(directory.glob("*.md")):
        book = path.stem
        for chunk in re.split(r"^## ", path.read_text(), flags=re.M)[1:]:
            title, _, body = chunk.partition("\n")
            ref = f"{book}#{slug(title)}"
            text = f"Runbook section {ref}: {title.strip()}\n\n{body.strip()}\n"
            documents.append(
                Document(f"runbook-{book}--{slug(title)}.md", text, {"ref": ref, "runbook": book})
            )
    return documents


class Incident(BaseModel):
    """A resolved case, as stored in the memory. Never includes the scenario name."""

    case_id: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    type: str = Field(pattern="^(TICKET|ALERT)$")
    description: str = Field(min_length=1, max_length=2000)
    station_id: str | None = None
    disk_id: str | None = None
    alert_code: str | None = None
    requester_team: str | None = None
    failed_stage: str
    owner_team: str
    cause: str = Field(min_length=1, max_length=2000)
    fix: str = Field(min_length=1, max_length=2000)
    fingerprint: list[str] = Field(default=[], max_length=200)
    resolved_at: str | None = None


def incident_document(incident: Incident) -> Document:
    lines = [
        f"# Past case {incident.case_id}: {incident.type} {incident.alert_code or ''}".rstrip(),
        "",
        f"Reported: {incident.description}",
        f"Station: {incident.station_id or '-'}  Disk: {incident.disk_id or '-'}",
        f"Failed stage: {incident.failed_stage}",
        f"Owner team: {incident.owner_team}",
        f"Cause: {incident.cause}",
        f"Fix: {incident.fix}",
        f"Resolved at: {incident.resolved_at or '-'}",
        f"Fingerprint: {' | '.join(incident.fingerprint)}",
    ]
    meta = {
        "case_id": incident.case_id,
        "type": incident.type,
        "failed_stage": incident.failed_stage,
        "owner_team": incident.owner_team,
    }
    return Document(f"incident-{incident.case_id}.md", "\n".join(lines) + "\n", meta)


def history_incidents(path: Path = HISTORY_FILE) -> list[Incident]:
    """The synthetic past cases. Their "scenario" key (the answer) is dropped here."""
    incidents = []
    for line in path.read_text().splitlines():
        if line.strip():
            record = json.loads(line)
            incidents.append(
                Incident.model_validate(
                    {k: v for k, v in record.items() if k in Incident.model_fields}
                )
            )
    return incidents


# --- search ------------------------------------------------------------------------


def build_question(description: str, fingerprint: list[str]) -> str:
    """What we ask RAGFlow: the requester's words plus the fault's traces in the logs."""
    traces = [t for t in fingerprint if not t.startswith(NEUTRAL_PREFIXES)]
    words = [re.sub(r"[#:=_/]+", " ", t).strip() for t in traces]
    return " ".join([description.strip(), *words]).strip()


def overlap(a: list[str], b: list[str]) -> float:
    """Jaccard similarity of two fingerprints, ignoring firmware/schema tokens."""
    left = {t for t in a if not t.startswith(NEUTRAL_PREFIXES)}
    right = {t for t in b if not t.startswith(NEUTRAL_PREFIXES)}
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


class RunbookHit(BaseModel):
    ref: str
    text: str
    similarity: float


class IncidentHit(BaseModel):
    case_id: str
    text: str
    similarity: float
    fingerprint_overlap: float


class SearchResult(BaseModel):
    question: str
    runbooks: list[RunbookHit]
    incidents: list[IncidentHit]
    # True when a past case left the same traces: "seen before" rather than "new problem".
    seen_before: bool


def parse_runbook_chunks(chunks: list[dict]) -> list[RunbookHit]:
    hits, seen = [], set()
    for chunk in chunks:
        content = chunk.get("content", "")
        match = RUNBOOK_HEADER.search(content)
        if not match or match.group(1) in seen:
            continue
        seen.add(match.group(1))
        hits.append(
            RunbookHit(ref=match.group(1), text=content, similarity=chunk.get("similarity", 0))
        )
    return hits


def rank_incident_chunks(chunks: list[dict], fingerprint: list[str]) -> list[IncidentHit]:
    """Best fingerprint overlap first; RAGFlow's score breaks ties."""
    hits, seen = [], set()
    for chunk in chunks:
        content = chunk.get("content", "")
        case = CASE_HEADER.search(content)
        if not case or case.group(1) in seen:
            continue
        seen.add(case.group(1))
        stored = FINGERPRINT_LINE.search(content)
        tokens = [t for t in stored.group(1).split(" | ") if t] if stored else []
        hits.append(
            IncidentHit(
                case_id=case.group(1),
                text=content,
                similarity=chunk.get("similarity", 0),
                fingerprint_overlap=round(overlap(fingerprint, tokens), 3),
            )
        )
    return sorted(hits, key=lambda h: (h.fingerprint_overlap, h.similarity), reverse=True)


# --- the service -------------------------------------------------------------------


def document_state(doc: dict) -> str:
    """READY, FAILED or WAITING. RAGFlow 1.0 reports ingestion_status; older versions run."""
    state = str(doc.get("ingestion_status") or doc.get("run") or "").upper()
    if state in ("DONE", "COMPLETED"):
        return "READY"
    if state.startswith("FAIL"):
        return "FAILED"
    return "WAITING"


class Knowledge:
    def __init__(self, client: RagflowClient, settings: Settings):
        self.client = client
        self.settings = settings

    def _store(self, dataset: str, documents: list[Document]) -> dict:
        """Upload what is not there yet, tag it, start parsing. Safe to run twice."""
        dataset_id = self.client.dataset_id(dataset)
        existing = {d.get("name") for d in self.client.documents(dataset_id)}
        new_ids = []
        for doc in documents:
            if doc.name in existing:
                continue
            doc_id = self.client.upload(dataset_id, doc.name, doc.text)
            if doc.meta:
                self.client.set_metadata(dataset_id, doc_id, doc.meta)
            new_ids.append(doc_id)
        if new_ids:
            self.client.parse(dataset_id, new_ids)
        return {"uploaded": len(new_ids), "skipped": len(documents) - len(new_ids)}

    def seed(self) -> dict:
        return {
            "runbooks": self._store(self.settings.runbooks_dataset, runbook_documents()),
            "incidents": self._store(
                self.settings.incidents_dataset,
                [incident_document(i) for i in history_incidents()],
            ),
        }

    def add_incident(self, incident: Incident) -> bool:
        """True if stored now, False if this case was already in the memory."""
        result = self._store(self.settings.incidents_dataset, [incident_document(incident)])
        return result["uploaded"] == 1

    def status(self) -> dict:
        """Per dataset: how many documents, and how many are searchable (parsed)."""
        out = {}
        for name in (self.settings.runbooks_dataset, self.settings.incidents_dataset):
            docs = self.client.documents(self.client.dataset_id(name))
            states = [document_state(d) for d in docs]
            out[name] = {
                "documents": len(docs),
                "ready": states.count("READY"),
                "failed": states.count("FAILED"),
            }
        return out

    def search(self, description: str, fingerprint: list[str]) -> SearchResult:
        s = self.settings
        question = build_question(description, fingerprint)
        options = {
            "similarity_threshold": s.similarity_threshold,
            "keyword_weight": s.keyword_weight,
        }
        runbook_chunks = self.client.retrieve(
            question,
            [self.client.dataset_id(s.runbooks_dataset)],
            top=s.top_runbooks * 3,
            **options,
        )
        incident_chunks = self.client.retrieve(
            question, [self.client.dataset_id(s.incidents_dataset)], top=CANDIDATES, **options
        )
        incidents = rank_incident_chunks(incident_chunks, fingerprint)[: s.top_incidents]
        return SearchResult(
            question=question,
            runbooks=parse_runbook_chunks(runbook_chunks)[: s.top_runbooks],
            incidents=incidents,
            seen_before=bool(incidents) and incidents[0].fingerprint_overlap >= SEEN_BEFORE,
        )
