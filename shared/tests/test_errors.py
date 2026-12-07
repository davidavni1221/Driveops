import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from shared.errors import (
    ConflictError,
    DependencyUnavailableError,
    InvalidInputError,
    NotFoundError,
    UnauthorizedError,
    install_error_handlers,
)


class Item(BaseModel):
    name: str


def make_app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/missing")
    def missing():
        raise NotFoundError("case 7 not found")

    @app.get("/conflict")
    def conflict():
        raise ConflictError("cannot resolve without a note", code="NOTE_REQUIRED")

    @app.get("/down")
    def down():
        raise DependencyUnavailableError("telemetry did not answer")

    @app.get("/bug")
    def bug():
        raise RuntimeError("secret internal detail")

    @app.get("/invalid")
    def invalid():
        raise InvalidInputError("unknown station S9", code="UNKNOWN_STATION")

    @app.get("/secret")
    def secret():
        raise UnauthorizedError("missing token")

    @app.post("/items")
    def create(item: Item):
        return item

    return app


@pytest.fixture
def client() -> TestClient:
    # raise_server_exceptions=False: get the 500 response instead of the exception.
    return TestClient(make_app(), raise_server_exceptions=False)


def assert_error(response, status: int, code: str, retryable: bool) -> dict:
    assert response.status_code == status
    error = response.json()["error"]
    assert set(error) == {"code", "message", "request_id", "retryable"}
    assert error["code"] == code
    assert error["retryable"] is retryable
    return error


def test_not_found(client):
    error = assert_error(client.get("/missing"), 404, "NOT_FOUND", False)
    assert error["message"] == "case 7 not found"


def test_conflict_with_custom_code(client):
    assert_error(client.get("/conflict"), 409, "NOTE_REQUIRED", False)


def test_dependency_down_is_retryable(client):
    assert_error(client.get("/down"), 503, "DEPENDENCY_UNAVAILABLE", True)


def test_validation_error(client):
    error = assert_error(client.post("/items", json={}), 422, "VALIDATION_ERROR", False)
    assert "name" in error["message"]


def test_invalid_input_rule(client):
    assert_error(client.get("/invalid"), 422, "UNKNOWN_STATION", False)


def test_unauthorized(client):
    assert_error(client.get("/secret"), 401, "UNAUTHORIZED", False)


def test_unknown_url_uses_same_format(client):
    assert_error(client.get("/no-such-path"), 404, "NOT_FOUND", False)


def test_unexpected_error_hides_details(client):
    error = assert_error(client.get("/bug"), 500, "INTERNAL_ERROR", False)
    assert "secret" not in error["message"]
