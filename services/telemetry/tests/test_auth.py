import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

RUN = {"run_id": "run-1", "station_id": "S2", "disk_id": "D-1"}
EVENT = {
    "event_id": "e-1",
    "run_id": "run-1",
    "station_id": "S2",
    "seq": 1,
    "stage": "UPLOAD",
    "status": "STARTED",
    "progress": {"bytes_done": 0, "bytes_total": 1},
    "ts": "2026-12-12T08:00:00Z",
}
LOGS = {"stage": "UPLOAD", "first_line": 1, "lines": ["2026-12-12T08:00:00Z INFO [upload] x"]}


@pytest.fixture
def anonymous(tmp_path):
    """A client without the Authorization header, on a server that has a token."""
    settings = Settings(db_path=str(tmp_path / "t.db"), run_workers=False, station_token="secret")
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong"},
        {"Authorization": "secret"},  # no "Bearer"
        {"Authorization": "Basic secret"},
    ],
)
@pytest.mark.parametrize(
    ("path", "body"),
    [("/runs", RUN), ("/runs/run-1/events", EVENT), ("/runs/run-1/logs", LOGS)],
)
def test_station_endpoints_need_the_token(anonymous, headers, path, body):
    response = anonymous.post(path, json=body, headers=headers)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


def test_right_token_is_accepted(anonymous):
    response = anonymous.post("/runs", json=RUN, headers={"Authorization": "Bearer secret"})
    assert response.status_code == 201


def test_auth_is_checked_before_the_body(anonymous):
    """A stranger learns nothing about our validation rules."""
    assert anonymous.post("/runs", json={"bad": 1}).status_code == 401


def test_reads_stay_open_for_internal_services(anonymous):
    anonymous.post("/runs", json=RUN, headers={"Authorization": "Bearer secret"})
    assert anonymous.get("/runs").status_code == 200
    assert anonymous.get("/runs/run-1/context").status_code == 200
    assert anonymous.get("/health").status_code == 200


def test_missing_server_token_refuses_all_writes(tmp_path):
    settings = Settings(db_path=str(tmp_path / "t.db"), run_workers=False, station_token=None)
    with TestClient(create_app(settings)) as client:
        response = client.post("/runs", json=RUN, headers={"Authorization": "Bearer anything"})
        assert response.status_code == 503
        error = response.json()["error"]
        assert error["code"] == "AUTH_NOT_CONFIGURED"
        assert error["retryable"] is False
