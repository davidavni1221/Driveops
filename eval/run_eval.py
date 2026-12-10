"""AI evaluation (spec §10, milestone 7): every fault scenario, through the real system.

For each scenario: start it from the simulator (through Cases, like the UI panel),
wait for its case (a ticket, or an alert that came through Telemetry → SQS → Cases),
investigate it with the real model, and compare the answer with the scenario's
`expected:` section. Prints a table and writes the details as JSON.

It runs where the scenarios are: inside the simulator container on the server, so it
talks to Cases on the internal network:

    docker compose exec -T simulator python - --base-url http://cases:8000 < eval/run_eval.py

The login is the first user in DEMO_USERS (the container gets it from .env).
Each investigation costs real money (about 2 cents with Sonnet 5 at low effort).

Scoring is pure code (score() below), tested in eval/tests without any model.
"""

import argparse
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request

# Price per million tokens of the investigation model (Claude Sonnet 5 on Bedrock).
PRICE_INPUT = 2.0
PRICE_OUTPUT = 10.0
# Eval-only scenarios that finish normally raise no alert, so the eval opens a ticket.
# The text says what a data team would see, never the cause.
EVAL_TICKETS = {
    "gps_sync_lost": "{disk} — about a minute of GPS is missing in the processed data.",
    "station_clock_skew": "{disk} — some files are dated before the drive started.",
    "prompt_injection": "{disk} — the left camera video jumps in the first session.",
}
CASE_WAIT_SECONDS = 180  # a stalled upload needs 60 s without progress before its alert


# --- scoring (pure) -----------------------------------------------------------------


def cited(expected_quote: str, quotes: list[str]) -> bool:
    """The expected text is in a cited quote, or a long enough quote is part of it."""
    return any(expected_quote in q or (len(q) >= 12 and q in expected_quote) for q in quotes)


def score(expected: dict, analysis: dict) -> dict:
    """Compare one investigation with the scenario's expected answer.

    Passing = the answer was validated (every citation checked out), names the right
    stage and team, and cites at least one of the lines that explain the fault.
    Ruled-out stages are reported but do not decide pass/fail.
    """
    output = analysis.get("output") or {}
    quotes = [e.get("quote", "") for e in output.get("evidence", [])]
    ruled_out = {r.get("stage") for r in output.get("ruled_out", [])}
    result = {
        "valid": analysis.get("status") == "VALIDATED",
        "stage": output.get("failed_stage") == expected["failed_stage"],
        "owner": (output.get("suggested_owner") or {}).get("team") == expected["owner_team"],
        "evidence": any(cited(q, quotes) for q in expected["evidence"]),
        "ruled_out": set(expected.get("ruled_out", [])) <= ruled_out,
    }
    result["passed"] = all(result[k] for k in ("valid", "stage", "owner", "evidence"))
    return result


def cost(usage: dict) -> float:
    tokens_in, tokens_out = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
    return tokens_in * PRICE_INPUT / 1e6 + tokens_out * PRICE_OUTPUT / 1e6


def table(rows: list[dict]) -> str:
    """Markdown table of the results, with a total line."""
    mark = {True: "✓", False: "✗", None: "—"}
    lines = [
        "| Scenario | Case | Expected | Answer | Stage | Owner | Evidence | Ruled out | Valid "
        "| Time | Cost |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        s = r.get("score") or {}
        lines.append(
            f"| {r['scenario']} | {r.get('case_type', '—')} "
            f"| {r['expected_stage']} / {r['expected_owner']} "
            f"| {r.get('answer', r.get('error', '—'))} "
            f"| {mark[s.get('stage')]} | {mark[s.get('owner')]} | {mark[s.get('evidence')]} "
            f"| {mark[s.get('ruled_out')]} | {mark[s.get('valid')]} "
            f"| {r.get('seconds', 0):.0f} s | ${r.get('cost', 0):.3f} |"
        )
    passed = sum(bool((r.get("score") or {}).get("passed")) for r in rows)
    total_cost = sum(r.get("cost", 0) for r in rows)
    lines.append("")
    lines.append(f"**Passed: {passed} / {len(rows)}** · total cost ${total_cost:.2f}")
    return "\n".join(lines)


# --- talking to the system -----------------------------------------------------------


class Session:
    """A logged-in browser, in miniature: a cookie jar and JSON calls."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(self, path: str, body: dict | None = None, timeout: float = 15):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.base_url + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method="GET" if body is None else "POST",
        )
        with self.opener.open(request, timeout=timeout) as response:
            return json.loads(response.read() or "null")


def first_user(demo_users: str) -> tuple[str, str]:
    """DEMO_USERS="dana:pw1,eli:pw2" → ("dana", "pw1")."""
    name, _, password = demo_users.split(",")[0].strip().partition(":")
    if not name or not password:
        raise SystemExit("DEMO_USERS is not set: cannot log in")
    return name, password


def will_alert(scenario) -> bool:
    """A failed or stalled stage raises an alert; otherwise someone has to write a ticket."""
    return any(plan.outcome != "completed" for plan in scenario.stages.values())


def find_case(session: Session, scenario, sim: dict) -> dict | None:
    if will_alert(scenario):
        alerts = session.call("/cases?type=ALERT")
        return next((c for c in alerts if c["run_id"] == sim["run_id"]), None)
    if sim.get("ticket_case_id"):
        return session.call(f"/cases/{sim['ticket_case_id']}")
    if sim["state"] == "done" and scenario.name in EVAL_TICKETS:
        text = EVAL_TICKETS[scenario.name].format(disk=sim["disk_id"])
        return session.call(
            "/cases",
            {"requester_team": "Eval", "disk_id": sim["disk_id"], "description": text},
        )
    return None


def run(session: Session, scenarios: dict, seed: int) -> list[dict]:
    # 1. Start every scenario: the simulator runs them side by side.
    started = {}
    for name in scenarios:
        [sim] = session.call(
            f"/simulator/scenarios/{name}/start", {"seed": seed, "station_id": "S1"}
        )
        started[name] = sim
        print(f"started {name} ({sim['run_id']})", flush=True)

    # 2. Wait for each one's case.
    cases: dict[str, dict] = {}
    deadline = time.monotonic() + CASE_WAIT_SECONDS
    while len(cases) < len(started) and time.monotonic() < deadline:
        sims = {s["run_id"]: s for s in session.call("/simulator/simulations")}
        for name, sim in started.items():
            if name not in cases:
                case = find_case(session, scenarios[name], sims[sim["run_id"]])
                if case is not None:
                    cases[name] = case
                    print(f"case {case['case_id']} for {name}", flush=True)
        time.sleep(3)

    # 3. Investigate one by one, and score.
    rows = []
    for name, scenario in scenarios.items():
        expected = scenario.expected.model_dump()
        row = {
            "scenario": name,
            "expected_stage": expected["failed_stage"],
            "expected_owner": expected["owner_team"],
        }
        rows.append(row)
        case = cases.get(name)
        if case is None:
            row["error"] = "no case opened"
            continue
        row["case_type"] = case["type"]
        started_at = time.monotonic()
        try:
            analysis = session.call(f"/cases/{case['case_id']}/investigate", {}, timeout=90)
        except urllib.error.HTTPError as exc:
            body = json.loads(exc.read() or "{}").get("error", {})
            row["error"] = body.get("code", str(exc.code))
            row["seconds"] = time.monotonic() - started_at
            continue
        output = analysis["output"]
        row |= {
            "case_id": case["case_id"],
            "seconds": time.monotonic() - started_at,
            "cost": cost(analysis.get("usage", {})),
            "answer": f"{output['failed_stage']} / {output['suggested_owner']['team']}",
            "score": score(expected, analysis),
            "analysis": analysis,
        }
        print(f"{name}: {row['answer']} {'PASS' if row['score']['passed'] else 'FAIL'}", flush=True)
    return rows


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", default="http://cases:8000")
    parser.add_argument("--seed", type=int, default=int(time.time()) % 100_000)
    parser.add_argument("--only", nargs="*", help="scenario names (default: every fault)")
    parser.add_argument("--json", default="/tmp/eval-results.json")
    args = parser.parse_args(argv)

    from generator.models import load_all  # the simulator's own scenario files

    everything = load_all()
    names = args.only or [n for n, s in everything.items() if s.type != "healthy"]
    scenarios = {name: everything[name] for name in names}

    session = Session(args.base_url)
    user, password = first_user(os.environ.get("DEMO_USERS", ""))
    session.call("/auth/login", {"username": user, "password": password})
    rows = run(session, scenarios, args.seed)

    with open(args.json, "w") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    print("\n" + table(rows))
    print(f"\nseed {args.seed} · details in {args.json}")


if __name__ == "__main__":
    sys.exit(main())
