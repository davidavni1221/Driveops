import json
import sqlite3

import pytest

RUN = {"run_id": "run-1", "station_id": "S2", "disk_id": "D-1042"}
TOTAL = 1000


@pytest.fixture(autouse=True)
def run(client):
    client.post("/runs", json=RUN)


def event(seq: int, stage="UPLOAD", status="IN_PROGRESS", done=0, **extra) -> dict:
    body = {
        "event_id": f"run-1-{seq:04d}",
        "run_id": "run-1",
        "station_id": "S2",
        "seq": seq,
        "stage": stage,
        "status": status,
        "progress": {"bytes_done": done, "bytes_total": TOTAL},
        "error_code": None,
        "message": "",
        "ts": f"2026-12-12T08:00:{seq:02d}.000Z",
    }
    return body | extra


def post(client, body: dict):
    return client.post(f"/runs/{body['run_id']}/events", json=body)


def run_now(client) -> dict:
    return client.get("/runs/run-1").json()


# --- happy path ----------------------------------------------------------------


def test_first_event_updates_the_run(client, clock):
    response = post(client, event(1, status="STARTED"))
    assert response.status_code == 201
    body = response.json()
    assert body["duplicate"] is False
    assert body["applied"] is True
    assert body["run"]["stage"] == "UPLOAD"
    assert body["run"]["last_seq"] == 1
    assert body["run"]["last_progress_at"] == clock()
    assert body["run"]["last_report_at"] == clock()


def test_pipeline_completed_makes_the_run_ready(client):
    post(client, event(1, stage="PIPELINE", status="STARTED"))
    post(client, event(2, stage="PIPELINE", status="COMPLETED", done=TOTAL))
    assert run_now(client)["status"] == "READY"


# --- idempotency ---------------------------------------------------------------


def test_exact_duplicate_changes_nothing(client, sql):
    post(client, event(1, status="STARTED"))
    response = post(client, event(1, status="STARTED"))
    assert response.status_code == 200
    assert response.json()["duplicate"] is True
    assert len(sql("SELECT * FROM events")) == 1


def test_same_id_with_other_content_is_a_conflict(client):
    post(client, event(1, done=10))
    response = post(client, event(1, done=20))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "EVENT_CONFLICT"


# --- ordering ------------------------------------------------------------------


def test_older_seq_is_kept_but_does_not_move_state_back(client, sql):
    post(client, event(3, stage="PIPELINE", done=500))
    response = post(client, event(2, stage="UPLOAD", done=TOTAL))  # arrives late
    assert response.status_code == 201
    assert response.json()["applied"] is False
    run = run_now(client)
    assert (run["stage"], run["last_seq"], run["bytes_done"]) == ("PIPELINE", 3, 500)
    assert len(sql("SELECT * FROM events")) == 2  # still in history


# --- progress vs. report times (what the stall detector will use) -------------


def test_report_without_growth_does_not_count_as_progress(client, clock):
    post(client, event(1, stage="UPLOAD", done=100))
    progress_time = clock()
    clock.advance(30)
    post(client, event(2, stage="UPLOAD", done=100))  # alive, but stuck
    run = run_now(client)
    assert run["last_progress_at"] == progress_time
    assert run["last_report_at"] == clock()


def test_growth_counts_as_progress(client, clock):
    post(client, event(1, stage="UPLOAD", done=100))
    clock.advance(30)
    post(client, event(2, stage="UPLOAD", done=200))
    assert run_now(client)["last_progress_at"] == clock()


def test_new_stage_counts_as_progress_even_from_zero(client, clock):
    post(client, event(1, stage="UPLOAD", status="COMPLETED", done=TOTAL))
    clock.advance(30)
    post(client, event(2, stage="PIPELINE", status="STARTED", done=0))
    run = run_now(client)
    assert (run["stage"], run["bytes_done"]) == ("PIPELINE", 0)
    assert run["last_progress_at"] == clock()


def test_late_old_event_still_counts_as_a_report(client, clock):
    post(client, event(2, done=200))
    clock.advance(10)
    post(client, event(1, done=100))
    assert run_now(client)["last_report_at"] == clock()


# --- FAILED → outbox -----------------------------------------------------------


def test_failed_event_fails_the_run_and_writes_an_alert(client, sql, clock):
    failed = event(5, status="FAILED", error_code="UPLOAD_DISK_REMOVED", message="device removed")
    post(client, failed)
    assert run_now(client)["status"] == "FAILED"

    [row] = sql("SELECT * FROM outbox")
    assert row["message_id"] == "run-1-0005"
    assert row["published_at"] is None  # waits for the publisher (step 5)
    alert = json.loads(row["payload"])
    assert alert == {
        "message_id": "run-1-0005",
        "type": "ALERT",
        "alert_code": "UPLOAD_DISK_REMOVED",
        "run_id": "run-1",
        "station_id": "S2",
        "disk_id": "D-1042",
        "stage": "UPLOAD",
        "message": "device removed",
        "detected_at": clock(),
        "details": {},
    }


def test_duplicate_failed_event_writes_one_alert(client, sql):
    failed = event(5, status="FAILED", error_code="UPLOAD_DISK_REMOVED")
    post(client, failed)
    post(client, failed)
    assert len(sql("SELECT * FROM outbox")) == 1


def test_normal_events_write_no_alert(client, sql):
    post(client, event(1, status="STARTED"))
    post(client, event(2, done=500))
    assert sql("SELECT * FROM outbox") == []


def test_all_or_nothing_when_the_outbox_write_fails(client, sql):
    """If writing the alert fails, the event and the run update are rolled back too."""
    conn = sqlite3.connect(client.app.state.settings.db_path)
    with conn:  # occupy the message_id, so the outbox INSERT hits the UNIQUE rule
        conn.execute(
            "INSERT INTO outbox (message_id, payload, created_at) VALUES ('run-1-0005', '{}', 'x')"
        )
    conn.close()

    with pytest.raises(Exception):  # noqa: B017 - TestClient re-raises the server error
        post(client, event(5, status="FAILED", error_code="UPLOAD_DISK_REMOVED"))

    assert sql("SELECT * FROM events") == []
    run = run_now(client)
    assert (run["status"], run["last_seq"]) == ("IN_PROGRESS", 0)


# --- invalid input -------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"station_id": "S1"}, "STATION_MISMATCH"),
        ({"status": "FAILED"}, "VALIDATION_ERROR"),  # FAILED without error_code
        ({"error_code": "X"}, "VALIDATION_ERROR"),  # error_code on a normal event
        ({"progress": {"bytes_done": 2, "bytes_total": 1}}, "VALIDATION_ERROR"),
        ({"ts": "2026-12-12T08:00:00"}, "VALIDATION_ERROR"),  # no time zone
        ({"seq": 0}, "VALIDATION_ERROR"),
        ({"stage": "READY"}, "VALIDATION_ERROR"),
    ],
)
def test_invalid_event_is_rejected(client, sql, changes, code):
    response = post(client, event(1) | changes)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == code
    assert sql("SELECT * FROM events") == []


def test_run_id_must_match_the_url(client):
    response = client.post("/runs/run-1/events", json=event(1, run_id="run-2"))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "RUN_ID_MISMATCH"


def test_unknown_run_is_404(client):
    response = client.post("/runs/nope/events", json=event(1, run_id="nope"))
    assert response.status_code == 404
