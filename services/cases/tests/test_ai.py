"""Cases ↔ Analyzer: investigate a case, list its analyses, remember a resolved case."""

import json

import pytest
from conftest import an_analysis

REMEMBER = {"failed_stage": "VEHICLE", "cause": "Rear camera cable loose", "fix": "Reseated cable"}


def investigating(client, new_case, **fields) -> int:
    case_id = new_case(**({"run_id": "R-1", "station_id": "S2"} | fields))
    client.patch(f"/cases/{case_id}", json={"status": "INVESTIGATING"})
    return case_id


def resolved(client, new_case, owner="Vehicle") -> int:
    case_id = investigating(client, new_case)
    client.patch(f"/cases/{case_id}", json={"status": "ASSIGNED", "owner_team": owner})
    client.patch(f"/cases/{case_id}", json={"status": "RESOLVED", "note": "fixed"})
    return case_id


def sent(analyzer, path: str) -> list[dict]:
    return [json.loads(r.content) for r in analyzer.requests if r.url.path == path and r.content]


# --- investigate -------------------------------------------------------------------


def test_investigate_sends_the_case_and_returns_the_analysis(client, new_case, analyzer):
    case_id = investigating(client, new_case, requester_team="Perception")
    response = client.post(f"/cases/{case_id}/investigate")
    assert response.status_code == 200
    assert response.json()["status"] == "VALIDATED"
    (request,) = sent(analyzer, "/analyses")
    assert request == {
        "case_id": str(case_id),
        "run_id": "R-1",
        "type": "TICKET",
        "description": "no rear cam",
        "alert_code": None,
        "requester_team": "Perception",
    }


def test_investigate_never_changes_the_case_only_adds_history(client, new_case):
    case_id = investigating(client, new_case)
    before = client.get(f"/cases/{case_id}").json()
    client.post(f"/cases/{case_id}/investigate")
    after = client.get(f"/cases/{case_id}").json()
    assert {k: v for k, v in after.items() if k != "actions"} == {
        k: v for k, v in before.items() if k != "actions"
    }
    last = after["actions"][-1]
    assert last["type"] == "AI_INVESTIGATION" and last["user"] == "dana"
    assert last["note"] == "A-0001 VALIDATED: failed stage VEHICLE, suggested owner Vehicle"


def test_alert_without_message_uses_its_code(client, new_case, analyzer):
    case_id = investigating(
        client,
        new_case,
        type="ALERT",
        description="",
        stage="UPLOAD",
        error_code="UPLOAD_NO_PROGRESS",
    )
    client.post(f"/cases/{case_id}/investigate")
    (request,) = sent(analyzer, "/analyses")
    assert request["alert_code"] == "UPLOAD_NO_PROGRESS"
    assert request["description"] == "UPLOAD_NO_PROGRESS on D-1042"


def test_no_run_no_investigation(client, new_case, analyzer):
    case_id = new_case()  # a ticket not linked to a run yet
    response = client.post(f"/cases/{case_id}/investigate")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "NO_RUN_LINKED"
    assert analyzer.requests == []


@pytest.mark.parametrize(
    ("failure", "status", "code"),
    [
        ("down", 503, "ANALYZER_UNAVAILABLE"),
        ("slow", 503, "ANALYZER_TIMEOUT"),
        ((503, "AI_UNAVAILABLE"), 503, "AI_UNAVAILABLE"),
        ((404, "RUN_NOT_FOUND"), 404, "RUN_NOT_FOUND"),
    ],
)
def test_analyzer_errors_keep_their_code(client, new_case, analyzer, failure, status, code):
    case_id = investigating(client, new_case)
    if isinstance(failure, tuple):
        analyzer.error = failure
    else:
        setattr(analyzer, failure, True)
    response = client.post(f"/cases/{case_id}/investigate")
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    actions = client.get(f"/cases/{case_id}").json()["actions"]
    assert "AI_INVESTIGATION" not in [a["type"] for a in actions]  # nothing recorded


def test_ai_endpoints_need_login(client, new_case, analyzer):
    case_id = new_case(run_id="R-1")
    client.post("/auth/logout")
    assert client.post(f"/cases/{case_id}/investigate").status_code == 401
    assert client.get(f"/cases/{case_id}/analyses").status_code == 401
    assert client.post(f"/cases/{case_id}/remember", json=REMEMBER).status_code == 401
    assert analyzer.requests == []


def test_request_id_reaches_the_analyzer(client, new_case, analyzer):
    case_id = investigating(client, new_case)
    client.post(f"/cases/{case_id}/investigate", headers={"X-Request-ID": "req-77"})
    assert analyzer.requests[-1].headers["X-Request-ID"] == "req-77"


# --- analyses ----------------------------------------------------------------------


def test_analyses_of_the_case(client, new_case, analyzer):
    case_id = investigating(client, new_case)
    client.post(f"/cases/{case_id}/investigate")
    client.post(f"/cases/{case_id}/investigate")
    listed = client.get(f"/cases/{case_id}/analyses").json()
    assert [a["id"] for a in listed] == ["A-0002", "A-0001"]
    assert client.get("/cases/999/analyses").status_code == 404


# --- remember ----------------------------------------------------------------------


def test_resolved_case_goes_into_the_memory(client, new_case, analyzer):
    case_id = investigating(client, new_case)
    client.post(f"/cases/{case_id}/investigate")
    client.patch(f"/cases/{case_id}", json={"status": "ASSIGNED", "owner_team": "Vehicle"})
    client.patch(f"/cases/{case_id}", json={"status": "RESOLVED", "note": "fixed"})

    response = client.post(f"/cases/{case_id}/remember", json=REMEMBER)
    assert response.status_code == 200
    assert response.json() == {
        "incident_id": f"C-{case_id}",
        "stored": True,
        "fingerprint_from": "A-0001",
    }
    incident = analyzer.incidents[f"C-{case_id}"]
    assert incident["owner_team"] == "Vehicle"
    assert incident["cause"] == REMEMBER["cause"] and incident["fix"] == REMEMBER["fix"]
    assert incident["fingerprint"] == ["empty_sensor:rear_cam"]  # from the investigation
    assert incident["station_id"] == "S2" and incident["disk_id"] == "D-1042"
    last = client.get(f"/cases/{case_id}").json()["actions"][-1]
    assert last["type"] == "REMEMBERED" and last["owner_team"] == "Vehicle"


def test_remembering_twice_stores_once(client, new_case, analyzer):
    case_id = resolved(client, new_case)
    client.post(f"/cases/{case_id}/remember", json=REMEMBER)
    again = client.post(f"/cases/{case_id}/remember", json=REMEMBER).json()
    assert again["stored"] is False and len(analyzer.incidents) == 1
    types = [a["type"] for a in client.get(f"/cases/{case_id}").json()["actions"]]
    assert types[-2:] == ["REMEMBERED", "ALREADY_REMEMBERED"]


def test_rejected_analysis_does_not_give_its_fingerprint(client, new_case, analyzer):
    case_id = resolved(client, new_case)
    analyzer.analyses = [an_analysis(str(case_id), status="REJECTED", fingerprint=["x"])]
    result = client.post(f"/cases/{case_id}/remember", json=REMEMBER).json()
    assert result["fingerprint_from"] is None
    assert analyzer.incidents[f"C-{case_id}"]["fingerprint"] == []


def test_only_resolved_cases(client, new_case):
    case_id = investigating(client, new_case)
    response = client.post(f"/cases/{case_id}/remember", json=REMEMBER)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "NOT_RESOLVED"


def test_owner_from_body_when_case_was_never_assigned(client, new_case, analyzer):
    case_id = investigating(client, new_case)
    client.patch(f"/cases/{case_id}", json={"status": "RESOLVED", "note": "fixed"})
    missing = client.post(f"/cases/{case_id}/remember", json=REMEMBER)
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "OWNER_REQUIRED"
    ok = client.post(f"/cases/{case_id}/remember", json=REMEMBER | {"owner_team": "Infrastructure"})
    assert ok.status_code == 200
    assert analyzer.incidents[f"C-{case_id}"]["owner_team"] == "Infrastructure"


def test_memory_down_keeps_the_case_resolved(client, new_case, analyzer):
    case_id = resolved(client, new_case)
    analyzer.down = True
    response = client.post(f"/cases/{case_id}/remember", json=REMEMBER)
    assert response.status_code == 503
    case = client.get(f"/cases/{case_id}").json()
    assert case["status"] == "RESOLVED"
    assert case["actions"][-1]["type"] != "REMEMBERED"
    analyzer.down = False  # retry later works
    assert client.post(f"/cases/{case_id}/remember", json=REMEMBER).json()["stored"] is True


@pytest.mark.parametrize(
    "change",
    [
        {"cause": "x"},
        {"fix": ""},
        {"failed_stage": "MOON"},
        {"owner_team": "Marketing"},
        {"extra": 1},
    ],
)
def test_bad_remember_body(client, new_case, change):
    case_id = resolved(client, new_case)
    assert client.post(f"/cases/{case_id}/remember", json=REMEMBER | change).status_code == 422


# --- timeout -------------------------------------------------------------------------


def test_analyzer_timeout_leaves_room_for_one_model_retry(monkeypatch):
    """Spec §5: the model may be called twice (20 s each), so Cases waits 50 s, not 30."""
    from app.analyzer_client import AnalyzerClient
    from app.config import Settings

    monkeypatch.delenv("ANALYZER_TIMEOUT_SECONDS", raising=False)
    assert Settings.from_env().analyzer_timeout_seconds == 50
    assert AnalyzerClient("http://analyzer").http.timeout.read == 50
    monkeypatch.setenv("ANALYZER_TIMEOUT_SECONDS", "45")
    assert Settings.from_env().analyzer_timeout_seconds == 45
