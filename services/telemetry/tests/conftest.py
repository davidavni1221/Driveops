import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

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
    """A fresh app with its own empty database and a fake clock for every test."""
    settings = Settings(db_path=str(tmp_path / "telemetry.db"), run_workers=False)
    app = create_app(settings, clock=clock)
    # "with" runs the startup code (lifespan), which creates the tables.
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def sql(client):
    """Run a query directly on the test database, to check what was stored."""

    def query(statement: str, *params) -> list[sqlite3.Row]:
        conn = sqlite3.connect(client.app.state.settings.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(statement, params).fetchall()
        finally:
            conn.close()

    return query
