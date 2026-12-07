import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app import db
from app.config import Settings
from app.detector import check_stalls
from app.main import create_app

TOTAL = 1000


@pytest.fixture(autouse=True)
def run(client):
    client.post("/runs", json={"run_id": "run-1", "station_id": "S2", "disk_id": "D-4410"})


class Station:
    """Sends events for run-1 with increasing seq."""

    def __init__(self, client):
        self.client = client
        self.seq = 0

    def send(self, stage="UPLOAD", status="IN_PROGRESS", done=0, error_code=None):
        self.seq += 1
        response = self.client.post(
            "/runs/run-1/events",
            json={
                "event_id": f"run-1-{self.seq:04d}",
                "run_id": "run-1",
                "station_id": "S2",
                "seq": self.seq,
                "stage": stage,
                "status": status,
                "progress": {"bytes_done": done, "bytes_total": TOTAL},
                "error_code": error_code,
                "ts": "2026-12-12T08:00:00Z",
            },
        )
        assert response.status_code == 201


@pytest.fixture
def station(client):
    return Station(client)


@pytest.fixture
def check(client, clock):
    """Run the detector once at the fake clock's current time."""

    def run_check(stall_seconds: float = 60) -> list[str]:
        conn = db.connect(client.app.state.settings.db_path)
        try:
            return check_stalls(conn, clock(), stall_seconds)
        finally:
            conn.close()

    return run_check


def alerts(sql) -> list[dict]:
    return [json.loads(row["payload"]) for row in sql("SELECT payload FROM outbox ORDER BY id")]


# --- when to alert -------------------------------------------------------------


def test_no_alert_before_the_threshold(station, clock, check, sql):
    station.send(done=100)
    clock.advance(59)
    assert check() == []
    assert alerts(sql) == []


def test_alert_after_the_threshold(station, clock, check, sql):
    station.send(done=100)
    progress_time = clock()
    clock.advance(61)
    assert check() == ["run-1"]

    [alert] = alerts(sql)
    assert alert["alert_code"] == "UPLOAD_NO_PROGRESS"
    assert alert["message_id"] == "stall-run-1-1"
    assert alert["stage"] == "UPLOAD"
    assert alert["message"] == "no upload progress for 61 s; last report 61 s ago"
    assert alert["details"] == {
        "last_seq": 1,
        "bytes_done": 100,
        "bytes_total": TOTAL,
        "last_progress_at": progress_time,
        "last_report_at": progress_time,
    }


def test_station_alive_but_stuck_is_a_stall(station, clock, check, sql):
    """The upload_no_progress scenario: reports every 30 s, bytes never grow."""
    station.send(done=100)
    for _ in range(3):
        clock.advance(30)
        station.send(done=100)  # retrying, same bytes
    assert check() == ["run-1"]
    [alert] = alerts(sql)
    assert alert["message"] == "no upload progress for 90 s; last report 0 s ago"
    assert alert["message_id"] == "stall-run-1-4"  # bound to the seq it saw


def test_alerts_once_per_stall(station, clock, check, sql):
    station.send(done=100)
    clock.advance(61)
    check()
    for _ in range(5):
        clock.advance(30)
        station.send(done=100)  # still stuck, still reporting
        assert check() == []
    assert len(alerts(sql)) == 1


def test_alerts_again_after_progress_resumes_and_stops_again(station, clock, check, sql):
    station.send(done=100)
    clock.advance(61)
    check()
    station.send(done=200)  # progress resumed
    assert check() == []
    clock.advance(61)
    assert check() == ["run-1"]  # stuck again: a new stall
    assert [a["message_id"] for a in alerts(sql)] == ["stall-run-1-1", "stall-run-1-2"]


def test_progress_just_in_time_means_no_alert(station, clock, check, sql):
    station.send(done=100)
    clock.advance(50)
    station.send(done=150)
    clock.advance(11)  # 61 s since the first event, but only 11 s since progress
    assert check() == []


# --- when not to alert ---------------------------------------------------------


@pytest.mark.parametrize("stage", ["COPY", "PIPELINE"])
def test_only_upload_is_watched(station, clock, check, stage):
    station.send(stage=stage, done=100)
    clock.advance(300)
    assert check() == []


def test_failed_run_is_not_a_stall(station, clock, check, sql):
    station.send(done=100)
    station.send(status="FAILED", done=100, error_code="UPLOAD_FORBIDDEN")
    clock.advance(300)
    assert check() == []
    assert [a["alert_code"] for a in alerts(sql)] == ["UPLOAD_FORBIDDEN"]


def test_run_without_events_is_not_a_stall(clock, check):
    clock.advance(300)
    assert check() == []


def test_threshold_is_configurable(station, clock, check):
    station.send(done=100)
    clock.advance(11)
    assert check(stall_seconds=10) == ["run-1"]


# --- the background loop -------------------------------------------------------


def test_background_loop_finds_the_stall(tmp_path, clock):
    """End to end: the worker started by the app writes the alert by itself."""
    settings = Settings(db_path=str(tmp_path / "t.db"), stall_check_seconds=0.05, station_token="t")
    auth = {"Authorization": "Bearer t"}
    with TestClient(create_app(settings, clock=clock), headers=auth) as client:
        client.post("/runs", json={"run_id": "run-1", "station_id": "S2", "disk_id": "D-1"})
        Station(client).send(done=100)
        clock.advance(61)

        deadline = time.monotonic() + 3
        rows = []
        while not rows and time.monotonic() < deadline:
            conn = sqlite3.connect(settings.db_path)
            rows = conn.execute("SELECT message_id FROM outbox").fetchall()
            conn.close()
            time.sleep(0.05)
        assert rows == [("stall-run-1-1",)]
