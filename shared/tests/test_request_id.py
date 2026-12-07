import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from shared.errors import NotFoundError, install_error_handlers
from shared.request_id import (
    HEADER,
    RequestIdMiddleware,
    current_request_id,
    outgoing_headers,
)


def make_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)

    @app.get("/ok")
    def ok():
        return {"seen": current_request_id(), "forward": outgoing_headers()}

    @app.get("/missing")
    def missing():
        raise NotFoundError("nope")

    @app.get("/bug")
    def bug():
        raise RuntimeError("boom")

    return app


@pytest.fixture
def client() -> TestClient:
    return TestClient(make_app(), raise_server_exceptions=False)


def test_generates_id_when_missing(client):
    response = client.get("/ok")
    rid = response.headers[HEADER]
    assert re.fullmatch(r"[0-9a-f]{32}", rid)
    assert response.json()["seen"] == rid


def test_keeps_valid_incoming_id(client):
    response = client.get("/ok", headers={HEADER: "abc-123"})
    assert response.headers[HEADER] == "abc-123"
    assert response.json()["forward"] == {HEADER: "abc-123"}


def test_replaces_invalid_incoming_id(client):
    response = client.get("/ok", headers={HEADER: "x" * 200})
    assert response.headers[HEADER] != "x" * 200
    assert len(response.headers[HEADER]) == 32


def test_error_body_has_same_id(client):
    response = client.get("/missing", headers={HEADER: "req-7"})
    assert response.headers[HEADER] == "req-7"
    assert response.json()["error"]["request_id"] == "req-7"


def test_unexpected_error_still_has_id(client):
    response = client.get("/bug", headers={HEADER: "req-8"})
    assert response.status_code == 500
    assert response.headers[HEADER] == "req-8"
    assert response.json()["error"]["request_id"] == "req-8"


def test_id_is_cleared_after_request(client):
    client.get("/ok")
    assert current_request_id() is None
    assert outgoing_headers() == {}
