from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db
from app.cases import create_case
from app.config import Settings
from app.main import create_app
from app.telemetry_client import TelemetryClient


class FakeClock:
    """Server time that moves only when a test says so."""

    def __init__(self):
        self.now = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)

    def __call__(self) -> str:
        return self.now.isoformat(timespec="milliseconds")

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock():
    return FakeClock()


class FakeTelemetry:
    """Answers like the Telemetry service, through httpx.MockTransport (no network).

    The real TelemetryClient is used, so its URLs, headers and error handling are tested.
    """

    def __init__(self):
        self.runs: dict[str, list[dict]] = {}  # disk_id → runs, newest first
        self.down = False
        self.requests: list[httpx.Request] = []
        self.logs: dict[str, dict[str, list[str]]] = {}  # run_id → stage → lines

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        path, params = request.url.path, request.url.params
        if path == "/runs":
            return httpx.Response(200, json=self.runs.get(params["disk_id"], []))
        parts = path.strip("/").split("/")  # runs/<id>/context | runs/<id>/logs
        if len(parts) == 3 and parts[1] in self.logs:
            if parts[2] == "context":
                return httpx.Response(200, json={"run": {"run_id": parts[1]}, "events": []})
            if parts[2] == "logs":
                if params["stage"] == "BAD":
                    error = {"code": "INVALID_RANGE", "message": "'to' is before 'from'"}
                    return httpx.Response(422, json={"error": error})
                lines = self.logs[parts[1]].get(params["stage"], [])
                first, last = int(params["from"]), int(params.get("to", len(lines)))
                page = [
                    {"line_no": n, "text": lines[n - 1]}
                    for n in range(first, last + 1)
                    if n <= len(lines)
                ]
                return httpx.Response(200, json={"total_lines": len(lines), "lines": page})
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})

    def add_run(self, disk_id: str, run_id: str, station_id: str = "S2") -> None:
        run = {"run_id": run_id, "station_id": station_id, "disk_id": disk_id}
        self.runs.setdefault(disk_id, []).insert(0, run)
        self.logs.setdefault(run_id, {})

    def client(self) -> TelemetryClient:
        return TelemetryClient("http://telemetry", transport=httpx.MockTransport(self.handle))


@pytest.fixture
def telemetry():
    return FakeTelemetry()


STATION_TOKEN = "test-station-token"


def make_settings(tmp_path, **changes) -> Settings:
    fields = {
        "db_path": str(tmp_path / "cases.db"),
        "run_workers": False,
        "demo_users": "dana:pw-dana,yossi:pw-yossi",
        "session_secret": "test-secret",
        "station_token": STATION_TOKEN,
    }
    return Settings(**(fields | changes))


def login(client: TestClient, user: str = "dana") -> None:
    """Log in; the TestClient keeps the cookie for the next requests, like a browser."""
    response = client.post("/auth/login", json={"username": user, "password": f"pw-{user}"})
    assert response.status_code == 200, response.text


@pytest.fixture
def settings_with(tmp_path):
    """Test settings with some fields changed: settings_with(session_secret="")."""
    return lambda **changes: make_settings(tmp_path, **changes)


@pytest.fixture
def station():
    """Headers of the simulator calling with the station token."""
    return {"Authorization": f"Bearer {STATION_TOKEN}"}


@pytest.fixture
def anonymous(tmp_path, clock, telemetry):
    """A client that has not logged in."""
    app = create_app(make_settings(tmp_path), clock=clock, telemetry=telemetry.client())
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def client(anonymous):
    """A client logged in as dana."""
    login(anonymous)
    return anonymous


@pytest.fixture
def new_case(client, clock):
    """Insert a case directly (the ticket API and the alert consumer come in steps 2-3)."""

    def make(**fields) -> int:
        conn = db.connect(client.app.state.settings.db_path)
        try:
            with db.write_transaction(conn):
                defaults = {"type": "TICKET", "disk_id": "D-1042", "description": "no rear cam"}
                return create_case(conn, user="system", now=clock(), **(defaults | fields))
        finally:
            conn.close()

    return make
