import io
import json
import logging

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from shared.logging_config import configure_logging
from shared.request_id import HEADER, RequestIdMiddleware

logger = logging.getLogger("test")


@pytest.fixture
def stream():
    out = io.StringIO()
    configure_logging("demo", level="INFO", stream=out)
    yield out
    logging.getLogger().handlers = []


def lines(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_line_is_json_with_main_fields(stream):
    logger.info("hello %s", "world")
    [entry] = lines(stream)
    assert entry["message"] == "hello world"
    assert entry["level"] == "INFO"
    assert entry["service"] == "demo"
    assert entry["request_id"] is None
    assert entry["ts"].endswith("+00:00")


def test_extra_fields_are_included(stream):
    logger.info("run created", extra={"run_id": "r-42", "seq": 17})
    [entry] = lines(stream)
    assert entry["run_id"] == "r-42"
    assert entry["seq"] == 17


def test_uvicorn_color_message_is_dropped(stream):
    logger.info("started", extra={"color_message": "\x1b[36mstarted\x1b[0m"})
    [entry] = lines(stream)
    assert "color_message" not in entry


def test_exception_is_included(stream):
    try:
        raise ValueError("bad value")
    except ValueError:
        logger.exception("failed")
    [entry] = lines(stream)
    assert "ValueError: bad value" in entry["exception"]


def test_level_filters_debug(stream):
    logger.debug("hidden")
    assert lines(stream) == []


def test_request_id_inside_a_request(stream):
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)

    @app.get("/ok")
    def ok():
        logger.info("inside")
        return {}

    TestClient(app).get("/ok", headers={HEADER: "req-9"})
    entry = next(e for e in lines(stream) if e["message"] == "inside")
    assert entry["request_id"] == "req-9"


def test_outgoing_http_requests_are_not_logged(stream):
    """httpx writes a line per request; the service it calls logs that request already."""
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    client.get("http://localhost:8003/simulations")
    assert lines(stream) == []


def test_httpx_warnings_still_show(stream):
    logging.getLogger("httpx").warning("something went wrong")
    [entry] = lines(stream)
    assert entry["level"] == "WARNING"
