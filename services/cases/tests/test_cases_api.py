import pytest


def patch(client, case_id: int, user: str = "dana", **body):
    client.post("/auth/login", json={"username": user, "password": f"pw-{user}"})
    return client.patch(f"/cases/{case_id}", json=body)


def test_new_case_is_open_and_unassigned(client, new_case):
    case = client.get(f"/cases/{new_case()}").json()
    assert case["status"] == "OPEN"
    assert case["owner_team"] is None
    assert [a["type"] for a in case["actions"]] == ["OPENED"]


def test_full_flow_with_history(client, new_case, clock):
    case_id = new_case()
    clock.advance(60)
    patch(client, case_id, status="INVESTIGATING")
    clock.advance(60)
    patch(client, case_id, status="ASSIGNED", owner_team="Vehicle", note="camera hardware")
    clock.advance(60)
    patch(client, case_id, owner_team="Station Support", user="yossi")
    clock.advance(60)
    response = patch(client, case_id, status="RESOLVED", note="replaced the camera")

    assert response.status_code == 200
    case = response.json()
    assert case["status"] == "RESOLVED"
    assert case["owner_team"] == "Station Support"
    assert case["updated_at"] == clock()
    history = [(a["type"], a["user"], a["to_status"], a["owner_team"]) for a in case["actions"]]
    assert history == [
        ("OPENED", "system", "OPEN", None),
        ("STATUS_CHANGED", "dana", "INVESTIGATING", None),
        ("ASSIGNED", "dana", "ASSIGNED", "Vehicle"),
        ("REASSIGNED", "yossi", None, "Station Support"),
        ("STATUS_CHANGED", "dana", "RESOLVED", None),
    ]
    assert case["actions"][-1]["note"] == "replaced the camera"
    assert len({a["at"] for a in case["actions"]}) == 5  # each action has its own time


def test_resolve_straight_from_investigating(client, new_case):
    case_id = new_case()
    patch(client, case_id, status="INVESTIGATING")
    response = patch(client, case_id, status="RESOLVED", note="fixed by ops")
    assert response.json()["status"] == "RESOLVED"


def test_note_only(client, new_case):
    case_id = new_case()
    case = patch(client, case_id, note="looking").json()
    assert case["status"] == "OPEN"
    assert case["actions"][-1]["type"] == "NOTE"


@pytest.mark.parametrize(
    ("steps", "body", "status", "code"),
    [
        ([], {"status": "RESOLVED", "note": "x"}, 409, "ILLEGAL_TRANSITION"),  # skip
        ([], {"status": "OPEN"}, 409, "ILLEGAL_TRANSITION"),  # same status
        (["INVESTIGATING"], {"status": "RESOLVED"}, 422, "NOTE_REQUIRED"),
        (["INVESTIGATING"], {"status": "ASSIGNED"}, 422, "OWNER_REQUIRED"),
        ([], {"owner_team": "Vehicle"}, 409, "ILLEGAL_TRANSITION"),
        ([], {"owner_team": "Nobody"}, 422, "VALIDATION_ERROR"),  # unknown team
        ([], {}, 422, "VALIDATION_ERROR"),  # nothing to do
        ([], {"note": ""}, 422, "VALIDATION_ERROR"),
    ],
)
def test_rejected_changes_leave_the_case_as_it_was(client, new_case, steps, body, status, code):
    case_id = new_case()
    for step in steps:
        patch(client, case_id, status=step)
    before = client.get(f"/cases/{case_id}").json()

    response = patch(client, case_id, **body)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert client.get(f"/cases/{case_id}").json() == before


def test_missing_case_is_404(client):
    response = patch(client, 999, note="x")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "CASE_NOT_FOUND"


def test_one_alert_case_per_run_stage_and_code(new_case):
    """FR2, enforced by the database itself (a UNIQUE index)."""
    import sqlite3

    alert = {"type": "ALERT", "run_id": "run-1", "stage": "UPLOAD", "error_code": "X"}
    new_case(**alert)
    with pytest.raises(sqlite3.IntegrityError):
        new_case(**alert)
    new_case(**(alert | {"error_code": "Y"}))  # another code is another case
