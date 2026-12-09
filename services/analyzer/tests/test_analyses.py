"""POST /analyses and GET /analyses/{id}: the whole investigation with fake neighbours."""

import pytest
from fake_ragflow import FakeRagflow
from fakes import FakeLLM, FakeTelemetry, an_investigation
from fastapi.testclient import TestClient

from app.config import Settings
from app.extraction import extract
from app.llm import AiUnavailableError, Evidence
from app.main import create_app

SETTINGS = Settings(ragflow_api_key="test-key")


def citing(run, text: str):
    """An answer whose one citation is the excerpt line that contains `text`."""
    ex = next(e for e in extract(run.logs).excerpts if text in e.text)
    return an_investigation(evidence=[Evidence(stage=ex.stage, line=ex.line, quote=text)])


@pytest.fixture
def world(generated):
    run = generated("rear_cam_missing", seed=3)
    return {
        "run": run,
        "telemetry": FakeTelemetry([run]),
        "ragflow": FakeRagflow(),
        "llm": FakeLLM(citing(run, "MANIFEST sensor=rear_cam files=0")),
    }


@pytest.fixture
def client(world):
    app = create_app(
        SETTINGS,
        ragflow=world["ragflow"].client(),
        telemetry=world["telemetry"].client(),
        llm=world["llm"],
        clock=lambda: "2026-12-12T10:00:00.000+00:00",
    )
    with TestClient(app) as c:
        c.post("/knowledge/seed")
        yield c


def a_request(world, **changes) -> dict:
    body = {
        "case_id": "C-7",
        "run_id": world["run"].run_id,
        "type": "TICKET",
        "description": f"{world['run'].disk_id} — the rear camera folder is empty",
        "requester_team": "Perception",
    }
    return body | changes


def test_investigation_is_stored_and_readable(client, world):
    response = client.post("/analyses", json=a_request(world))
    assert response.status_code == 201
    analysis = response.json()
    assert analysis["id"].startswith("A-")
    assert analysis["case_id"] == "C-7" and analysis["status"] == "VALIDATED"
    assert analysis["attempts"] == 1 and analysis["problems"] == []
    assert analysis["output"]["failed_stage"] == "VEHICLE"
    assert analysis["model"] == "fake-model" and analysis["prompt_version"]
    assert "empty_sensor:rear_cam" in analysis["fingerprint"]
    assert analysis["created_at"] == "2026-12-12T10:00:00.000+00:00"

    again = client.get(f"/analyses/{analysis['id']}")
    assert again.status_code == 200 and again.json() == analysis


def test_the_model_gets_logs_memory_and_case(client, world, scenarios):
    client.post("/analyses", json=a_request(world))
    ((system, user),) = world["llm"].calls
    assert "data" in system
    for evidence in scenarios["rear_cam_missing"].expected.evidence:
        assert evidence in user
    assert world["run"].disk_id in user and "Perception" in user
    assert "same fault seen before" in user and "[vehicle#empty-sensor-in-the-manifest]" in user


def test_memory_result_is_kept_with_the_analysis(client, world):
    memory = client.post("/analyses", json=a_request(world)).json()["memory"]
    assert memory["available"] and memory["seen_before"]
    assert memory["past_cases"] and all(c.startswith("H-") for c in memory["past_cases"])
    assert "vehicle#empty-sensor-in-the-manifest" in memory["runbook_refs"]


def test_all_log_pages_are_fetched(client, world):
    client.post("/analyses", json=a_request(world))
    pages = [r for r in world["telemetry"].requests if r.url.path.endswith("/logs")]
    total = sum(len(lines) for lines in world["run"].logs.values())
    assert total > 2000 * 3  # so some stage needs two pages
    fetched = sum(int(r.url.params["to"]) - int(r.url.params["from"]) + 1 for r in pages)
    assert fetched == total


def test_investigates_without_memory_when_ragflow_is_down(client, world):
    world["ragflow"].down = True
    response = client.post("/analyses", json=a_request(world))
    assert response.status_code == 201
    assert response.json()["memory"] == {
        "available": False,
        "seen_before": False,
        "past_cases": [],
        "runbook_refs": [],
    }
    assert "unavailable" in world["llm"].calls[0][1]


def test_model_failure_is_ai_unavailable_and_nothing_is_stored(client, world):
    world["llm"].error = AiUnavailableError("the model did not answer in time")
    response = client.post("/analyses", json=a_request(world))
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "AI_UNAVAILABLE" and error["retryable"] is True
    import sqlite3

    with sqlite3.connect(SETTINGS.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM analyses").fetchone()[0] == 0


def test_telemetry_down_is_503(client, world):
    world["telemetry"].down = True
    response = client.post("/analyses", json=a_request(world))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "TELEMETRY_UNAVAILABLE"
    assert world["llm"].calls == []


def test_unknown_run_is_404(client, world):
    response = client.post("/analyses", json=a_request(world, run_id="R-nope"))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "RUN_NOT_FOUND"


def test_unknown_analysis_is_404(client):
    response = client.get("/analyses/A-nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "ANALYSIS_NOT_FOUND"


@pytest.mark.parametrize("change", [{"type": "EMAIL"}, {"description": ""}, {"run_id": ""}])
def test_bad_request_is_422(client, world, change):
    assert client.post("/analyses", json=a_request(world, **change)).status_code == 422


def test_request_id_reaches_telemetry(client, world):
    client.post("/analyses", json=a_request(world), headers={"X-Request-ID": "req-9"})
    assert all(r.headers["X-Request-ID"] == "req-9" for r in world["telemetry"].requests)


# --- validation and the one retry --------------------------------------------------

INVENTED = an_investigation(evidence=[Evidence(stage="COPY", line=99999, quote="made up line")])


def test_invalid_answer_is_retried_once_with_the_problems(client, world):
    good = world["llm"].answers[0]
    world["llm"].answers = [INVENTED, good]
    analysis = client.post("/analyses", json=a_request(world)).json()
    assert analysis["status"] == "VALIDATED" and analysis["attempts"] == 2
    assert analysis["problems"] == [] and analysis["output"] == good.model_dump()
    first, second = world["llm"].calls
    assert "<validation_feedback>" not in first[1]
    assert second[1].startswith(first[1])  # same prompt, plus the feedback
    assert "COPY line 99999): this line was not in the logs block" in second[1]
    assert analysis["usage"]["input_tokens"] == 200  # both attempts counted


def test_second_invalid_answer_is_rejected_and_kept(client, world):
    world["llm"].answers = [INVENTED]
    analysis = client.post("/analyses", json=a_request(world)).json()
    assert len(world["llm"].calls) == 2  # one retry, not more
    assert analysis["status"] == "REJECTED" and analysis["attempts"] == 2
    assert analysis["problems"] == [
        "evidence 1 (COPY line 99999): this line was not in the logs block"
    ]
    stored = client.get(f"/analyses/{analysis['id']}").json()
    assert stored["status"] == "REJECTED" and stored["problems"] == analysis["problems"]


def test_refs_are_checked_against_what_the_memory_returned(client, world):
    good = world["llm"].answers[0]
    used = good.model_copy(update={"runbook_refs": ["vehicle#empty-sensor-in-the-manifest"]})
    world["llm"].answers = [used]
    analysis = client.post("/analyses", json=a_request(world)).json()
    assert analysis["status"] == "VALIDATED" and analysis["attempts"] == 1


def test_without_memory_no_ref_can_be_valid(client, world):
    world["ragflow"].down = True
    good = world["llm"].answers[0]
    world["llm"].answers = [good.model_copy(update={"past_cases": ["H-001"]})]
    analysis = client.post("/analyses", json=a_request(world)).json()
    assert analysis["status"] == "REJECTED"
    assert analysis["problems"] == ["past case 'H-001' was not given in <past_cases>"]


def test_analyses_of_a_case_newest_first(client, world):
    clock = iter([f"2026-12-12T1{h}:00:00.000+00:00" for h in range(3)])
    client.app.state.clock = lambda: next(clock)
    first = client.post("/analyses", json=a_request(world)).json()
    client.post("/analyses", json=a_request(world, case_id="C-other"))
    second = client.post("/analyses", json=a_request(world)).json()
    listed = client.get("/analyses", params={"case_id": "C-7"}).json()
    assert [a["id"] for a in listed] == [second["id"], first["id"]]
    assert client.get("/analyses", params={"case_id": "C-none"}).json() == []
    assert client.get("/analyses").status_code == 422
