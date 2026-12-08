TICKET = {
    "requester_team": "DI",
    "disk_id": "D-1042",
    "description": "D-1042 — no rear camera footage.",
}


def open_ticket(client, **changes):
    return client.post("/cases", json=TICKET | changes, headers={"X-Demo-User": "sim-di"})


def test_ticket_is_linked_to_the_disk_run(client, telemetry):
    telemetry.add_run("D-1042", "run-7")
    response = open_ticket(client)
    assert response.status_code == 201
    case = response.json()
    assert (case["type"], case["status"], case["owner_team"]) == ("TICKET", "OPEN", None)
    assert (case["run_id"], case["station_id"]) == ("run-7", "S2")
    assert case["requester_team"] == "DI"
    assert [(a["type"], a["note"]) for a in case["actions"]] == [
        ("OPENED", ""),
        ("RUN_LINKED", "linked to run run-7"),
    ]


def test_newest_run_wins_when_a_disk_was_retried(client, telemetry):
    telemetry.add_run("D-1042", "run-1")
    telemetry.add_run("D-1042", "run-2")  # the retry, newer
    case = open_ticket(client).json()
    assert case["run_id"] == "run-2"
    assert "newest of 2 runs" in case["actions"][-1]["note"]


def test_ticket_is_saved_when_telemetry_is_down(client, telemetry):
    telemetry.down = True
    response = open_ticket(client)
    assert response.status_code == 201  # never lose a team's request
    case = response.json()
    assert case["run_id"] is None
    assert case["actions"][-1]["type"] == "RUN_LINK_PENDING"
    assert "telemetry unavailable" in case["actions"][-1]["note"]


def test_link_is_retried_when_the_case_is_read(client, telemetry):
    telemetry.down = True
    case_id = open_ticket(client).json()["case_id"]

    telemetry.down = False
    telemetry.add_run("D-1042", "run-7")
    case = client.get(f"/cases/{case_id}").json()
    assert case["run_id"] == "run-7"
    assert [a["type"] for a in case["actions"]][-1] == "RUN_LINKED"

    client.get(f"/cases/{case_id}")  # already linked: nothing more happens
    assert len(client.get(f"/cases/{case_id}").json()["actions"]) == 3


def test_disk_with_no_run_yet(client):
    case = open_ticket(client).json()
    assert case["run_id"] is None
    assert "no run found" in case["actions"][-1]["note"]


def test_request_id_is_forwarded_to_telemetry(client, telemetry):
    client.post("/cases", json=TICKET, headers={"X-Request-ID": "req-42", "X-Demo-User": "sim-di"})
    [request] = telemetry.requests
    assert request.headers["X-Request-ID"] == "req-42"
    assert request.url.path == "/runs"
    assert request.url.params["disk_id"] == "D-1042"


def test_who_opened_it_is_recorded(client):
    case = open_ticket(client).json()
    assert case["actions"][0]["user"] == "sim-di"


def test_invalid_ticket_is_rejected(client):
    assert open_ticket(client, description="").status_code == 422
    assert open_ticket(client, disk_id="has spaces").status_code == 422
    assert open_ticket(client, requester_team="x" * 41).status_code == 422
    assert open_ticket(client, type="ALERT").status_code == 422  # tickets only
