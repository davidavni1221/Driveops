"""Smoke test after a deploy (spec §10): runs inside the cases container on EC2.

    docker compose exec -T cases python - < deploy/smoke.py

1. every service answers /health (cases itself, and the others by their internal name);
2. log in with the first user of DEMO_USERS (from .env, which the container has);
3. one healthy run through the simulator, and it must finish.
Standard library only: the script is piped into the container, nothing is installed.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

CASES = "http://localhost:8000"
SERVICES = {
    "cases": CASES,
    "telemetry": "http://telemetry:8000",
    "analyzer": "http://analyzer:8000",
    "simulator": "http://simulator:8000",
}


def first_user(demo_users: str) -> tuple[str, str]:
    """'dana:pw1,yossi:pw2' → ('dana', 'pw1')."""
    first = demo_users.split(",")[0].strip()
    name, sep, password = first.partition(":")
    if not (name and sep and password):
        raise ValueError("DEMO_USERS must look like name:password[,name:password]")
    return name, password


class Session:
    def __init__(self, base: str = CASES):
        self.base = base
        self.http = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def call(self, path: str, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base + path,
            data,
            {"Content-Type": "application/json", "X-Request-ID": "smoke"},
            method="POST" if data is not None else "GET",
        )
        return json.load(self.http.open(request, timeout=10))


def check_health(get=lambda url: urllib.request.urlopen(url, timeout=3).status) -> list[str]:
    """Names of services that do not answer 200 on /health."""
    bad = []
    for name, base in SERVICES.items():
        try:
            if get(base + "/health") != 200:
                bad.append(name)
        except (urllib.error.URLError, OSError):
            bad.append(name)
    return bad


def healthy_run(session, wait_seconds: float = 120, poll: float = 1.0, sleep=time.sleep) -> dict:
    """Start one healthy run and wait until the simulator says it is done."""
    [started] = session.call("/simulator/scenarios/healthy/start", {"lines": 300})
    run_id = started["run_id"]
    for _ in range(int(wait_seconds / poll)):
        [state] = [s for s in session.call("/simulator/simulations") if s["run_id"] == run_id]
        if state["state"] != "running":
            break
        sleep(poll)
    if state["state"] != "done":
        raise RuntimeError(f"run {run_id} ended as {state['state']}: {state.get('error')}")
    return state


def main() -> int:
    bad = check_health()
    if bad:
        print("FAIL: no health from", ", ".join(bad))
        return 1
    print("ok: all 4 services healthy")
    session = Session()
    name, password = first_user(os.environ.get("DEMO_USERS", ""))
    session.call("/auth/login", {"username": name, "password": password})
    print("ok: logged in as", name)
    state = healthy_run(session)
    print(f"ok: healthy run {state['run_id']} done, {state['lines_sent']} log lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
