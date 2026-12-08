"""The simulator panel: Cases forwards to the internal simulator (no network in tests)."""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.simulator_client import SimulatorClient


class FakeSimulator:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.down = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        path = request.url.path
        if path == "/scenarios":
            return httpx.Response(200, json=[{"name": "healthy", "type": "healthy"}])
        if path == "/scenarios/healthy/start":
            return httpx.Response(202, json=[{"run_id": "run-healthy-1", "status": "running"}])
        if path == "/scenarios/nope/start":
            error = {"code": "SCENARIO_NOT_FOUND", "message": "no scenario nope"}
            return httpx.Response(404, json={"error": error})
        if path == "/simulations":
            return httpx.Response(200, json=[{"run_id": "run-healthy-1"}])
        if path == "/simulations/run-healthy-1/duplicate":
            return httpx.Response(200, json={"run_id": "run-healthy-1", "telemetry_status": 200})
        if path == "/simulations/broken/duplicate":
            return httpx.Response(500, json={"error": {"code": "INTERNAL"}})
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})


@pytest.fixture
def simulator():
    return FakeSimulator()


@pytest.fixture
def panel(settings_with, clock, telemetry, simulator):
    """A logged-in client whose simulator answers through the fake."""
    app = create_app(
        settings_with(),
        clock=clock,
        telemetry=telemetry.client(),
        simulator=SimulatorClient("http://simulator", httpx.MockTransport(simulator.handle)),
    )
    with TestClient(app) as client:
        client.post("/auth/login", json={"username": "dana", "password": "pw-dana"})
        yield client


def test_list_scenarios(panel):
    response = panel.get("/simulator/scenarios")
    assert response.status_code == 200
    assert response.json() == [{"name": "healthy", "type": "healthy"}]


def test_start_forwards_the_body_and_keeps_the_202(panel, simulator):
    body = {"station_id": "S2", "seed": 7, "count": 10}
    response = panel.post(
        "/simulator/scenarios/healthy/start", json=body, headers={"X-Request-ID": "req-7"}
    )
    assert response.status_code == 202
    assert response.json()[0]["run_id"] == "run-healthy-1"
    sent = simulator.requests[-1]
    assert (sent.method, sent.url.path) == ("POST", "/scenarios/healthy/start")
    assert httpx.Response(200, content=sent.content).json() == body
    assert sent.headers["X-Request-ID"] == "req-7"


def test_simulator_errors_pass_through(panel):
    response = panel.post("/simulator/scenarios/nope/start", json={})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "SCENARIO_NOT_FOUND"


def test_simulations_and_duplicate(panel):
    assert panel.get("/simulator/simulations").json() == [{"run_id": "run-healthy-1"}]
    response = panel.post("/simulator/simulations/run-healthy-1/duplicate")
    assert response.json()["telemetry_status"] == 200


def test_bad_names_never_reach_the_simulator(panel, simulator):
    assert panel.post("/simulator/scenarios/Bad..Name/start", json={}).status_code == 422
    assert panel.post("/simulator/simulations/a b/duplicate").status_code == 422
    assert simulator.requests == []


@pytest.mark.parametrize("how", ["down", "500"])
def test_simulator_trouble_is_503(panel, simulator, how):
    if how == "down":
        simulator.down = True
        response = panel.get("/simulator/scenarios")
    else:
        response = panel.post("/simulator/simulations/broken/duplicate")
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "SIMULATOR_UNAVAILABLE"
    assert error["retryable"] is True
