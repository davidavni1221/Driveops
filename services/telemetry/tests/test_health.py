from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "telemetry"}


def test_health_returns_request_id():
    response = client.get("/health", headers={"X-Request-ID": "req-1"})
    assert response.headers["X-Request-ID"] == "req-1"


def test_unknown_path_uses_error_format():
    response = client.get("/no-such-path")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
