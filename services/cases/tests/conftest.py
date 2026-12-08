from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import db
from app.cases import create_case
from app.config import Settings
from app.main import create_app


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


@pytest.fixture
def client(tmp_path, clock):
    settings = Settings(db_path=str(tmp_path / "cases.db"), run_workers=False)
    with TestClient(create_app(settings, clock=clock)) as test_client:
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
