"""Incident memory: documents, search, re-ranking and the /knowledge endpoints.

RAGFlow is replaced by FakeRagflow (tests/fake_ragflow.py); nothing leaves the machine.
"""

import json

import pytest
from fake_ragflow import FakeRagflow
from fastapi.testclient import TestClient

from app.config import Settings
from app.extraction import extract
from app.knowledge import (
    FINGERPRINT_LINE,
    HISTORY_FILE,
    RUNBOOKS_DIR,
    Incident,
    build_question,
    history_incidents,
    incident_document,
    overlap,
    rank_incident_chunks,
    runbook_documents,
)
from app.main import create_app
from generator.models import load_all

SETTINGS = Settings(ragflow_api_key="test-key")
SECTIONS = sum(p.read_text().count("\n## ") for p in RUNBOOKS_DIR.glob("*.md"))
FAILURES = sorted(n for n, s in load_all().items() if s.type != "healthy")
NEVER_SEEN = {"gps_sync_lost", "station_clock_skew", "station_reboot", "prompt_injection"}


@pytest.fixture
def fake():
    return FakeRagflow()


@pytest.fixture
def client(fake):
    with TestClient(create_app(SETTINGS, ragflow=fake.client())) as c:
        yield c


@pytest.fixture
def seeded(client):
    assert client.post("/knowledge/seed").status_code == 200
    return client


def an_incident(**changes) -> dict:
    incident = {
        "case_id": "C-1",
        "type": "TICKET",
        "description": "D-1 rear camera missing",
        "failed_stage": "VEHICLE",
        "owner_team": "Vehicle",
        "cause": "Rear camera not responding",
        "fix": "Reconnected the camera cable",
        "fingerprint": ["empty_sensor:rear_cam", "firmware:7.3.1"],
    }
    return incident | changes


# --- documents ---------------------------------------------------------------------


def test_one_runbook_document_per_section():
    docs = runbook_documents()
    refs = [d.meta["ref"] for d in docs]
    assert len(docs) == SECTIONS
    assert len(set(refs)) == len(refs)
    assert "upload#bad-sectors-and-read-retries" in refs
    assert "ownership#deciding-the-owner" in refs
    for doc in docs:
        assert doc.text.startswith(f"Runbook section {doc.meta['ref']}: ")


def test_history_documents_hide_the_scenario_name():
    records = [json.loads(line) for line in HISTORY_FILE.read_text().splitlines()]
    incidents = history_incidents()
    assert len(incidents) == 65
    names = {r["scenario"] for r in records}
    for incident in incidents:
        doc = incident_document(incident)
        assert not any(name in doc.text for name in names if "_" in name)
        assert set(doc.meta) == {"case_id", "type", "failed_stage", "owner_team"}


def test_incident_document_keeps_the_fingerprint_readable():
    incident = Incident(
        **an_incident(fingerprint=["WARN:upload:read retry sector=# attempt=#", "gap:UPLOAD"])
    )
    doc = incident_document(incident)
    assert doc.name == "incident-C-1.md"
    line = FINGERPRINT_LINE.search(doc.text).group(1)
    assert line.split(" | ") == incident.fingerprint


# --- search helpers ----------------------------------------------------------------


def test_question_uses_description_and_traces_but_not_firmware():
    question = build_question(
        "rear camera missing", ["empty_sensor:rear_cam", "firmware:7.3.1", "schema:4.1"]
    )
    assert question.startswith("rear camera missing")
    assert "empty sensor rear cam" in question
    assert "7.3.1" not in question and "4.1" not in question


def test_overlap():
    assert overlap(["a", "b"], ["a", "b", "firmware:1"]) == 1.0
    assert overlap(["a", "b"], ["b", "c"]) == pytest.approx(1 / 3)
    assert overlap(["a"], ["b"]) == 0.0
    # Same firmware alone is not the same fault.
    assert overlap(["firmware:7.3.1"], ["firmware:7.3.1"]) == 0.0


def test_fingerprint_beats_wording_when_ranking_past_cases():
    def chunk(case_id, fingerprint, similarity):
        doc = incident_document(Incident(**an_incident(case_id=case_id, fingerprint=fingerprint)))
        return {"content": doc.text, "similarity": similarity}

    chunks = [
        chunk("H-1", ["ERROR:upload:write failed errno=ENOSPC path=/spool"], 0.9),
        chunk("H-2", ["ERROR:pipeline:write failed errno=ENOSPC path=/output"], 0.4),
        chunk("H-2", ["ERROR:pipeline:write failed errno=ENOSPC path=/output"], 0.3),
    ]
    hits = rank_incident_chunks(chunks, ["ERROR:pipeline:write failed errno=ENOSPC path=/output"])
    assert [h.case_id for h in hits] == ["H-2", "H-1"]  # one hit per case
    assert hits[0].fingerprint_overlap == 1.0


# --- endpoints ---------------------------------------------------------------------


def test_seed_uploads_everything_once(seeded, fake):
    runbooks = fake.in_dataset("drivetrace-runbooks")
    incidents = fake.in_dataset("drivetrace-incidents")
    assert len(runbooks) == SECTIONS and len(incidents) == 65
    assert all(d["run"] == "DONE" for d in runbooks + incidents)
    assert {d["meta"]["owner_team"] for d in incidents} >= {"Vehicle", "Infrastructure"}

    again = seeded.post("/knowledge/seed").json()
    assert again == {
        "runbooks": {"uploaded": 0, "skipped": SECTIONS},
        "incidents": {"uploaded": 0, "skipped": 65},
    }
    assert len(fake.docs) == SECTIONS + 65


def test_status_counts_searchable_documents(seeded):
    status = seeded.get("/knowledge/status").json()
    assert status["drivetrace-runbooks"] == {"documents": SECTIONS, "ready": SECTIONS, "failed": 0}
    assert status["drivetrace-incidents"]["ready"] == 65


def test_documents_are_read_page_by_page(fake):
    """RAGFlow pages are at most 100 documents; seeding again must see all of them."""
    client = fake.client()
    for n in range(230):
        client.upload("ds-1", f"case-{n}.md", "text")
    names = {d["name"] for d in client.documents("ds-1")}
    assert len(names) == 230


def test_status_counts_failed_and_waiting_documents(seeded, fake):
    docs = list(fake.in_dataset("drivetrace-runbooks"))
    docs[0]["run"], docs[1]["run"] = "FAIL", "UNSTART"
    status = seeded.get("/knowledge/status").json()["drivetrace-runbooks"]
    assert status == {"documents": SECTIONS, "ready": SECTIONS - 2, "failed": 1}


def test_a_resolved_case_is_stored_once(client, fake):
    first = client.post("/knowledge/incidents", json=an_incident())
    assert first.status_code == 202 and first.json()["stored"] is True
    again = client.post("/knowledge/incidents", json=an_incident())
    assert again.status_code == 200 and again.json()["stored"] is False
    (doc,) = fake.in_dataset("drivetrace-incidents")
    assert doc["meta"] == {
        "case_id": "C-1",
        "type": "TICKET",
        "failed_stage": "VEHICLE",
        "owner_team": "Vehicle",
    }


@pytest.mark.parametrize(
    "change", [{"case_id": "../x"}, {"type": "EMAIL"}, {"cause": ""}, {"fingerprint": "x"}]
)
def test_bad_incident_is_rejected(client, change):
    response = client.post("/knowledge/incidents", json=an_incident(**change))
    assert response.status_code == 422


def test_search_returns_runbooks_and_past_cases(seeded):
    past = next(i for i in history_incidents() if "empty_sensor:rear_cam" in i.fingerprint)
    body = {"description": "D-1 rear camera missing", "fingerprint": past.fingerprint}
    result = seeded.post("/knowledge/search", json=body).json()
    assert 1 <= len(result["runbooks"]) <= 3
    assert "vehicle#sensor-never-recorded" in [r["ref"] for r in result["runbooks"]]
    assert 1 <= len(result["incidents"]) <= 3
    assert "empty_sensor:rear_cam" in result["incidents"][0]["text"]
    assert result["incidents"][0]["fingerprint_overlap"] == 1.0
    assert result["seen_before"] is True


@pytest.mark.parametrize("name", FAILURES)
def test_new_run_finds_its_past_cases_or_says_new(seeded, scenarios, generated, name):
    """The full path: extract a fresh run, ask the memory, check what comes back."""
    run = generated(name, seed=7)
    fingerprint = extract(run.logs).fingerprint
    description = scenarios[name].ticket.text if scenarios[name].ticket else name
    result = seeded.post(
        "/knowledge/search", json={"description": description, "fingerprint": fingerprint}
    ).json()
    if name in NEVER_SEEN:
        assert result["seen_before"] is False
        assert all(h["fingerprint_overlap"] < 0.6 for h in result["incidents"])
    else:
        assert result["seen_before"] is True
        top = result["incidents"][0]
        assert f"Owner team: {scenarios[name].expected.owner_team}" in top["text"]


# --- errors ------------------------------------------------------------------------


def test_missing_api_key_means_not_configured(fake):
    with TestClient(create_app(Settings(), ragflow=fake.client(api_key=""))) as client:
        response = client.get("/knowledge/status")
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "KNOWLEDGE_NOT_CONFIGURED" and error["retryable"] is False
    assert fake.requests == []  # did not even try


def test_wrong_api_key_means_not_configured(fake):
    with TestClient(create_app(SETTINGS, ragflow=fake.client(api_key="wrong"))) as client:
        response = client.get("/knowledge/status")
    assert response.json()["error"]["code"] == "KNOWLEDGE_NOT_CONFIGURED"


def test_missing_dataset_says_what_to_create(fake):
    fake.datasets = {"ds-0": "drivetrace-runbooks"}
    with TestClient(create_app(SETTINGS, ragflow=fake.client())) as client:
        response = client.post("/knowledge/seed")
    assert response.status_code == 503
    assert "drivetrace-incidents" in response.json()["error"]["message"]


@pytest.mark.parametrize("failure", ["down", "error_code"])
def test_ragflow_failure_is_retryable(client, fake, failure):
    setattr(fake, failure, True if failure == "down" else 100)
    response = client.post("/knowledge/search", json={"description": "x"})
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "KNOWLEDGE_UNAVAILABLE" and error["retryable"] is True


def test_request_id_is_forwarded_to_ragflow(client, fake):
    client.get("/knowledge/status", headers={"X-Request-ID": "req-42"})
    assert fake.requests and all(r.headers["X-Request-ID"] == "req-42" for r in fake.requests)
