import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.sender import Sender, Simulation
from generator.build import generate
from generator.models import load_all

TOKEN = "sim-token"


class FakeServers:
    """Answers like Telemetry (http://telemetry) and Cases (http://cases); records calls."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict, httpx.Headers]] = []
        self.events_seen: set[str] = set()
        self.fail_next = 0  # answer 503 to this many calls (to test retries)
        self.status_for: dict[str, int] = {}  # path → forced status

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        host, path = request.url.host, request.url.path
        self.calls.append((host, path, body, request.headers))
        if self.fail_next:
            self.fail_next -= 1
            return httpx.Response(503)
        if path in self.status_for:
            return httpx.Response(self.status_for[path], json={})
        if host == "cases":
            return httpx.Response(201, json={"case_id": 7})
        if path.endswith("/events"):
            duplicate = body["event_id"] in self.events_seen
            self.events_seen.add(body["event_id"])
            return httpx.Response(200 if duplicate else 201, json={})
        return httpx.Response(201, json={})

    def posted(self, host: str, suffix: str) -> list[dict]:
        return [b for h, p, b, _ in self.calls if h == host and p.endswith(suffix)]


@pytest.fixture
def servers():
    return FakeServers()


@pytest.fixture
def client(servers):
    settings = Settings(
        telemetry_url="http://telemetry",
        cases_url="http://cases",
        station_token=TOKEN,
        event_seconds=0,
    )
    app = create_app(settings, transport=httpx.MockTransport(servers.handle), background=False)
    with TestClient(app) as test_client:
        yield test_client


def start(client, name: str, **body):
    return client.post(f"/scenarios/{name}/start", json={"seed": 1, "lines": 300} | body)


def test_lists_all_scenarios(client):
    names = {s["name"] for s in client.get("/scenarios").json()}
    assert len(names) == 21
    assert {"healthy", "rear_cam_missing", "upload_no_progress"} <= names


def test_ticket_scenario_sends_everything_in_order(client, servers):
    response = start(client, "rear_cam_missing", station_id="S2")
    assert response.status_code == 202
    [sim] = response.json()
    assert sim["state"] == "done"
    assert sim["run_id"] == "run-rear_cam_missing-1"

    expected = generate(load_all()["rear_cam_missing"], 1, lines=300, station_id="S2")
    # 1. the run, 2. every event in seq order, 3. the logs, 4. the ticket
    assert servers.posted("telemetry", "/runs") == [
        {"run_id": "run-rear_cam_missing-1", "station_id": "S2", "disk_id": "D-1042"}
    ]
    events = servers.posted("telemetry", "/events")
    assert [e["seq"] for e in events] == list(range(1, len(expected.events) + 1))
    batches = servers.posted("telemetry", "/logs")
    assert [(b["stage"], b["first_line"], len(b["lines"])) for b in batches] == [
        ("UPLOAD", 1, len(expected.logs["UPLOAD"])),
        ("PIPELINE", 1, len(expected.logs["PIPELINE"])),
    ]
    assert servers.posted("cases", "/cases") == [
        {
            "requester_team": "DI",
            "disk_id": "D-1042",
            "description": "D-1042 — no rear camera footage.",
        }
    ]
    assert sim["ticket_case_id"] == 7
    assert sim["events_sent"] == sim["events_total"]


def test_every_call_carries_the_station_token(client, servers):
    start(client, "healthy")
    assert all(h["Authorization"] == f"Bearer {TOKEN}" for _, _, _, h in servers.calls)


def test_request_id_is_forwarded(client, servers):
    client.post("/scenarios/healthy/start", json={"seed": 1}, headers={"X-Request-ID": "sim-1"})
    assert {h["X-Request-ID"] for _, _, _, h in servers.calls} == {"sim-1"}


def test_stalled_upload_stops_before_the_pipeline(client, servers):
    start(client, "upload_no_progress")
    stages = {e["stage"] for e in servers.posted("telemetry", "/events")}
    assert stages == {"UPLOAD"}
    assert servers.posted("cases", "/cases") == []  # an alert scenario: no ticket


def test_logs_are_sent_in_batches_of_1000(client, servers):
    start(client, "healthy", lines=2500)
    log = generate(load_all()["healthy"], 1, lines=2500, disk_id="D-000001").logs["UPLOAD"]
    assert 2000 < len(log) < 3000
    upload = [b for b in servers.posted("telemetry", "/logs") if b["stage"] == "UPLOAD"]
    assert [(b["first_line"], len(b["lines"])) for b in upload] == [
        (1, 1000),
        (1001, 1000),
        (2001, len(log) - 2000),
    ]
    assert [line for b in upload for line in b["lines"]] == log


def test_background_runs_get_their_own_disks(client):
    sims = start(client, "healthy", count=3, seed=10).json()
    assert [s["disk_id"] for s in sims] == ["D-000010", "D-000011", "D-000012"]


def test_same_run_twice_is_refused(client):
    start(client, "healthy")
    response = start(client, "healthy")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "RUN_EXISTS"


def test_unknown_scenario(client):
    assert start(client, "nope").status_code == 404


def test_duplicate_event_is_answered_as_duplicate(client):
    run_id = start(client, "healthy").json()[0]["run_id"]
    response = client.post(f"/simulations/{run_id}/duplicate")
    assert response.json()["telemetry_status"] == 200  # Telemetry: duplicate, no change


def test_simulation_status(client):
    run_id = start(client, "healthy").json()[0]["run_id"]
    assert client.get(f"/simulations/{run_id}").json()["state"] == "done"
    assert client.get("/simulations").json()[0]["run_id"] == run_id
    assert client.get("/simulations/nope").status_code == 404


# --- retries -------------------------------------------------------------------


def make_sender(servers) -> Sender:
    transport = httpx.MockTransport(servers.handle)
    return Sender(
        httpx.Client(base_url="http://telemetry", transport=transport),
        httpx.Client(base_url="http://cases", transport=transport),
        TOKEN,
        event_seconds=0,
        sleep=lambda seconds: None,
    )


def simulate(servers, name="healthy") -> Simulation:
    scenario = load_all()[name]
    run = generate(scenario, 1, lines=100)
    sim = Simulation(run.run_id, name, run.disk_id, run.station_id, len(run.events))
    make_sender(servers).run(run, scenario, sim)
    return sim


def test_a_failed_call_is_retried(servers):
    servers.fail_next = 2  # two 503s, then OK
    sim = simulate(servers)
    assert sim.state == "done"
    assert [p for _, p, _, _ in servers.calls[:3]] == ["/runs", "/runs", "/runs"]


def test_gives_up_after_three_attempts(servers):
    servers.fail_next = 3
    sim = simulate(servers)
    assert sim.state == "failed"
    assert "503" in sim.error
    assert len(servers.calls) == 3


def test_client_errors_are_not_retried(servers):
    servers.status_for["/runs"] = 401  # e.g. a wrong token: retrying won't help
    sim = simulate(servers)
    assert sim.state == "failed"
    assert "401" in sim.error
    assert len(servers.calls) == 1
