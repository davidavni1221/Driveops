import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client(tmp_path):
    """A fresh app with its own empty database for every test."""
    app = create_app(Settings(db_path=str(tmp_path / "telemetry.db")))
    # "with" runs the startup code (lifespan), which creates the tables.
    with TestClient(app) as test_client:
        yield test_client
