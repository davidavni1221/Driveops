"""The smoke script's logic, without a network (the real run is in CI's docker job)."""

import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import smoke  # noqa: E402


def test_first_user():
    assert smoke.first_user("dana:pw1,yossi:pw2") == ("dana", "pw1")
    assert smoke.first_user(" dana:a:b ") == ("dana", "a:b")


@pytest.mark.parametrize("value", ["", "dana", "dana:", ":pw"])
def test_first_user_needs_name_and_password(value):
    with pytest.raises(ValueError):
        smoke.first_user(value)


def test_health_reports_each_bad_service():
    def get(url):
        if "analyzer" in url:
            raise urllib.error.URLError("refused")
        return 503 if "simulator" in url else 200

    assert smoke.check_health(get) == ["analyzer", "simulator"]
    assert smoke.check_health(lambda url: 200) == []


class FakeSession:
    def __init__(self, states):
        self.states = list(states)  # what /simulator/simulations shows, call by call
        self.calls = []

    def call(self, path, body=None):
        self.calls.append((path, body))
        if path.endswith("/start"):
            return [{"run_id": "run-healthy-1"}]
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        other = {"run_id": "older", "state": "failed"}
        return [other, {"run_id": "run-healthy-1", "lines_sent": 900, **state}]


def test_healthy_run_waits_until_done():
    session = FakeSession([{"state": "running"}, {"state": "running"}, {"state": "done"}])
    state = smoke.healthy_run(session, sleep=lambda s: None)
    assert state["state"] == "done"
    assert session.calls[0] == ("/simulator/scenarios/healthy/start", {"lines": 300})


def test_failed_run_fails_the_smoke_test():
    session = FakeSession([{"state": "failed", "error": "telemetry 503"}])
    with pytest.raises(RuntimeError, match="telemetry 503"):
        smoke.healthy_run(session, sleep=lambda s: None)


def test_run_that_never_finishes_fails():
    session = FakeSession([{"state": "running"}])
    with pytest.raises(RuntimeError, match="running"):
        smoke.healthy_run(session, wait_seconds=3, poll=1, sleep=lambda s: None)
