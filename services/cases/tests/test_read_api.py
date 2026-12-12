import pytest

from shared.errors import InvalidInputError


@pytest.fixture
def cases(new_case):
    """Four cases with different type, station, status and owner."""
    return {
        "ticket": new_case(type="TICKET", station_id="S1", run_id="run-1"),
        "alert_s2": new_case(
            type="ALERT", station_id="S2", run_id="run-2", stage="UPLOAD", error_code="X"
        ),
        "alert_s3": new_case(
            type="ALERT", station_id="S3", run_id="run-3", stage="UPLOAD", error_code="Y"
        ),
        "no_run": new_case(type="TICKET", disk_id="D-9"),
    }


def ids(response) -> set[int]:
    assert response.status_code == 200
    return {case["case_id"] for case in response.json()}


# --- the queue -----------------------------------------------------------------


def test_queue_lists_everything_newest_first(client, cases, clock):
    clock.advance(10)
    client.patch(f"/cases/{cases['ticket']}", json={"note": "touched"})
    queue = client.get("/cases").json()
    assert len(queue) == 4
    assert queue[0]["case_id"] == cases["ticket"]  # most recent activity
    assert "actions" not in queue[0]  # the list stays light


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"type": "ALERT"}, {"alert_s2", "alert_s3"}),
        ({"station_id": "S2"}, {"alert_s2"}),
        ({"type": "TICKET", "station_id": "S1"}, {"ticket"}),
        ({"status": "INVESTIGATING"}, {"alert_s3"}),
        # The open queue: several statuses at once (?status=OPEN&status=INVESTIGATING).
        ({"status": ["OPEN", "INVESTIGATING"]}, {"ticket", "alert_s2", "alert_s3", "no_run"}),
        ({"status": ["OPEN"]}, {"ticket", "alert_s2", "no_run"}),
        ({"status": ["ASSIGNED", "RESOLVED"]}, set()),
        ({"owner_team": "Vehicle"}, {"alert_s3"}),
        ({"owner_team": "UNASSIGNED"}, {"ticket", "alert_s2", "no_run"}),
    ],
)
def test_queue_filters(client, cases, params, expected):
    case = cases["alert_s3"]
    client.patch(f"/cases/{case}", json={"status": "INVESTIGATING"})
    client.patch(f"/cases/{case}", json={"note": "x"})
    if params.get("owner_team") in ("Vehicle", "UNASSIGNED"):
        client.patch(f"/cases/{case}", json={"status": "ASSIGNED", "owner_team": "Vehicle"})
    assert ids(client.get("/cases", params=params)) == {cases[name] for name in expected}


@pytest.mark.parametrize(
    "params",
    [
        {"status": "CLOSED"},
        {"status": ["OPEN", "CLOSED"]},
        {"type": "BUG"},
        {"owner_team": "Nobody"},
    ],
)
def test_unknown_filter_values_are_rejected(client, params):
    assert client.get("/cases", params=params).status_code == 422


# --- the case page -------------------------------------------------------------


def test_case_page_includes_run_data(client, telemetry, cases):
    telemetry.logs["run-1"] = {}
    case = client.get(f"/cases/{cases['ticket']}").json()
    assert case["run_data"] == "ok"
    assert case["run_context"]["run"]["run_id"] == "run-1"
    assert case["actions"]  # history is there too


def test_case_page_works_when_telemetry_is_down(client, telemetry, cases):
    telemetry.down = True
    response = client.get(f"/cases/{cases['ticket']}")
    assert response.status_code == 200  # the page still works...
    case = response.json()
    assert case["run_data"] == "unavailable"  # ...and says why run data is missing
    assert case["run_context"] is None
    assert case["actions"]


def test_case_without_a_run(client, cases):
    case = client.get(f"/cases/{cases['no_run']}").json()
    assert (case["run_data"], case["run_context"]) == ("no_run", None)


def test_run_unknown_to_telemetry(client, cases):
    assert client.get(f"/cases/{cases['alert_s2']}").json()["run_data"] == "not_found"


# --- the log viewer ------------------------------------------------------------


def test_logs_are_read_through_cases(client, telemetry, cases):
    telemetry.logs["run-1"] = {"UPLOAD": [f"line {n}" for n in range(1, 11)]}
    response = client.get(
        f"/cases/{cases['ticket']}/logs",
        params={"stage": "UPLOAD", "from": 4, "to": 6},
        headers={"X-Request-ID": "req-logs"},
    )
    assert response.status_code == 200
    assert [line["text"] for line in response.json()["lines"]] == ["line 4", "line 5", "line 6"]

    sent = telemetry.requests[-1]
    assert sent.url.path == "/runs/run-1/logs"
    assert dict(sent.url.params) == {"stage": "UPLOAD", "from": "4", "to": "6"}
    assert sent.headers["X-Request-ID"] == "req-logs"


def test_logs_when_telemetry_is_down(client, telemetry, cases):
    telemetry.down = True
    response = client.get(f"/cases/{cases['ticket']}/logs", params={"stage": "UPLOAD"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "TELEMETRY_UNAVAILABLE"
    assert response.json()["error"]["retryable"] is True


def test_logs_of_a_case_without_a_run(client, cases):
    response = client.get(f"/cases/{cases['no_run']}/logs", params={"stage": "UPLOAD"})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NO_RUN_LINKED"


def test_logs_input_is_checked(client, cases):
    url = f"/cases/{cases['ticket']}/logs"
    assert client.get(url).status_code == 422  # stage is required
    assert client.get(url, params={"stage": "READY"}).status_code == 422
    assert client.get(url, params={"stage": "UPLOAD", "from": 0}).status_code == 422


def test_search_is_passed_on_to_telemetry(client, telemetry, cases):
    telemetry.logs["run-1"] = {"UPLOAD": ["line 1"]}
    response = client.get(
        f"/cases/{cases['ticket']}/logs",
        params={"stage": "UPLOAD", "from": 51, "level": "WARN,ERROR", "q": "reset", "limit": 2},
    )
    assert response.status_code == 200
    sent = dict(telemetry.requests[-1].url.params)
    assert sent == {
        "stage": "UPLOAD",
        "from": "51",
        "level": "WARN,ERROR",
        "q": "reset",
        "limit": "2",
    }


def test_bad_level_from_telemetry_is_a_422(client, telemetry, cases):
    telemetry.logs["run-1"] = {}
    response = client.get(
        f"/cases/{cases['ticket']}/logs", params={"stage": "UPLOAD", "level": "LOUD"}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_LEVEL"


@pytest.mark.parametrize("params", [{"q": ""}, {"q": "x" * 201}, {"limit": 0}, {"limit": 2001}])
def test_search_input_is_checked(client, cases, params):
    url = f"/cases/{cases['ticket']}/logs"
    assert client.get(url, params={"stage": "UPLOAD"} | params).status_code == 422


def test_telemetry_validation_error_is_passed_on(telemetry):
    """Telemetry's 422 stays a 422 with its reason, not a misleading 503."""
    telemetry.logs["run-1"] = {}
    with pytest.raises(InvalidInputError) as info:
        telemetry.client().logs("run-1", "BAD", 1, None)
    assert info.value.code == "INVALID_RANGE"
    assert info.value.message == "'to' is before 'from'"
