"""Demo login: who may read and change cases (spec §8)."""

import base64
import json

import pytest
from fastapi.testclient import TestClient

from app.auth import COOKIE, SESSION_SECONDS
from app.main import create_app

TICKET = {"requester_team": "DI", "disk_id": "D-1042", "description": "no rear camera"}

PROTECTED = [
    ("GET", "/cases", None),
    ("GET", "/cases/1", None),
    ("GET", "/cases/1/logs?stage=UPLOAD", None),
    ("PATCH", "/cases/1", {"note": "x"}),
    ("POST", "/cases", TICKET),
    ("GET", "/auth/me", None),
    ("GET", "/simulator/scenarios", None),
    ("POST", "/simulator/scenarios/healthy/start", {}),
    ("GET", "/simulator/simulations", None),
    ("POST", "/simulator/simulations/run-1/duplicate", None),
]


def log_in(client, user="dana", password="pw-dana"):
    return client.post("/auth/login", json={"username": user, "password": password})


@pytest.mark.parametrize(("method", "path", "body"), PROTECTED)
def test_everything_needs_a_login(anonymous, method, path, body):
    response = anonymous.request(method, path, json=body)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


def test_login_sets_a_safe_cookie_and_me_answers(anonymous):
    response = log_in(anonymous)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE}=")
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    assert "Secure" not in cookie  # COOKIE_SECURE is off in tests (plain http)
    assert anonymous.get("/auth/me").json() == {"user": "dana"}


@pytest.mark.parametrize(
    ("user", "password"), [("dana", "wrong"), ("nobody", "pw-dana"), ("dana", "pw-yossi")]
)
def test_wrong_login_is_refused(anonymous, user, password):
    response = log_in(anonymous, user, password)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_LOGIN"
    assert COOKIE not in response.cookies


def test_logout_ends_the_session(client):
    assert client.post("/auth/logout").status_code == 200
    assert client.get("/auth/me").status_code == 401


def test_edited_cookie_is_refused(client):
    value = client.cookies[COOKIE]
    payload, signature = value.rsplit(".", 1)
    changed = ("0" if signature[0] != "0" else "1") + signature[1:]
    client.cookies.clear()  # replace the cookie, don't add a second one next to it
    client.cookies.set(COOKIE, f"{payload}.{changed}")
    assert client.get("/auth/me").status_code == 401


def test_cookie_with_another_user_name_is_refused(client):
    """Swapping the user inside the cookie breaks the signature."""
    payload, signature = client.cookies[COOKIE].rsplit(".", 1)
    data = json.loads(base64.urlsafe_b64decode(payload)) | {"u": "yossi"}
    forged = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
    client.cookies.clear()
    client.cookies.set(COOKIE, f"{forged}.{signature}")
    assert client.get("/auth/me").status_code == 401


def test_session_expires(client, clock):
    clock.advance(SESSION_SECONDS - 60)
    assert client.get("/auth/me").status_code == 200
    clock.advance(120)
    assert client.get("/auth/me").status_code == 401


def test_the_acting_user_comes_from_the_cookie(client, new_case):
    case_id = new_case()
    log_in(client, "yossi", "pw-yossi")
    case = client.patch(f"/cases/{case_id}", json={"note": "checking"}).json()
    assert case["actions"][-1]["user"] == "yossi"


def test_station_token_may_open_a_ticket(anonymous, station):
    response = anonymous.post("/cases", json=TICKET, headers=station)
    assert response.status_code == 201
    assert response.json()["actions"][0]["user"] == "simulator"


def test_station_token_opens_only_tickets(anonymous, station):
    """The token is for the simulator's POST /cases; it can't read or change cases."""
    assert anonymous.get("/cases", headers=station).status_code == 401
    assert anonymous.patch("/cases/1", json={"note": "x"}, headers=station).status_code == 401


def test_wrong_station_token_is_refused(anonymous):
    response = anonymous.post("/cases", json=TICKET, headers={"Authorization": "Bearer nope"})
    assert response.status_code == 401


@pytest.mark.parametrize(("missing", "read_status"), [("session_secret", 503), ("demo_users", 401)])
def test_missing_settings_refuse_logins(settings_with, clock, telemetry, missing, read_status):
    """A forgotten setting must not mean "open to everyone"."""
    app = create_app(settings_with(**{missing: ""}), clock=clock, telemetry=telemetry.client())
    with TestClient(app) as client:
        response = log_in(client)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "AUTH_NOT_CONFIGURED"
        assert client.get("/cases").status_code == read_status
