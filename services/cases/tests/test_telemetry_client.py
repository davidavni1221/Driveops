"""The client's error handling: every failure becomes a clear 503, never a crash."""

import httpx
import pytest

from app.telemetry_client import TelemetryClient
from shared.errors import DependencyUnavailableError, NotFoundError


def client_answering(handler) -> TelemetryClient:
    return TelemetryClient("http://telemetry", transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("refused"),
        httpx.ReadTimeout("slow"),
        httpx.ConnectTimeout("slow"),
    ],
)
def test_network_failures_become_503(failure):
    def handler(request):
        raise failure

    with pytest.raises(DependencyUnavailableError) as info:
        client_answering(handler).find_runs("D-1")
    assert info.value.code == "TELEMETRY_UNAVAILABLE"
    assert info.value.retryable is True


def test_server_error_becomes_503():
    with pytest.raises(DependencyUnavailableError):
        client_answering(lambda r: httpx.Response(500)).find_runs("D-1")


def test_404_stays_404():
    with pytest.raises(NotFoundError):
        client_answering(lambda r: httpx.Response(404, json={}))._get("/runs/x")


def test_timeout_is_three_seconds():
    client = TelemetryClient("http://telemetry")
    assert client.http.timeout.read == 3
    assert client.http.timeout.connect == 3
