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

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path == "/runs":
            return httpx.Response(200, json=self.runs.get(request.url.params["disk_id"], []))
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})

    def add_run(self, disk_id: str, run_id: str, station_id: str = "S2") -> None:
        run = {"run_id": run_id, "station_id": station_id, "disk_id": disk_id}
        self.runs.setdefault(disk_id, []).insert(0, run)

    def client(self) -> TelemetryClient:
        return TelemetryClient("http://telemetry", transport=httpx.MockTransport(self.handle))


@pytest.fixture
def telemetry():
    return FakeTelemetry()


@pytest.fixture
def client(tmp_path, clock, telemetry):
    settings = Settings(db_path=str(tmp_path / "cases.db"), run_workers=False)
    app = create_app(settings, clock=clock, telemetry=telemetry.client())
    with TestClient(app) as test_client:
        yield test_client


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
