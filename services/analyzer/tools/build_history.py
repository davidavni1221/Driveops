"""Build the incident memory's starting history: past resolved cases (synthetic).

For every scenario with a `history:` section, make `count` past cases on random disks,
stations and dates over the two months before the demo. Each case is generated from
real logs and fingerprinted by the same extraction a new investigation uses, so a
fault seen before matches its past cases exactly.

Run from the repo root after changing a scenario or the extraction:
    python services/analyzer/tools/build_history.py
tests/test_history.py rebuilds the file and fails if the committed copy is stale.

Not part of the service image: it needs the simulator's generator (dev only).
"""

import json
import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ANALYZER = ROOT / "services" / "analyzer"
OUTPUT = ANALYZER / "knowledge" / "history.jsonl"

START = datetime(2026, 10, 1, tzinfo=UTC)
SPAN_MINUTES = 64 * 24 * 60  # until early December
STATIONS = ("S1", "S2", "S3")


def _paths() -> None:
    if str(ANALYZER) not in sys.path:
        sys.path.insert(0, str(ANALYZER))
    if str(ROOT / "simulator") not in sys.path:
        sys.path.append(str(ROOT / "simulator"))  # last: its "app" must not shadow ours


def _alert_code(scenario) -> str | None:
    if scenario.alert_code:
        return scenario.alert_code
    return next((plan.error_code for plan in scenario.stages.values() if plan.error_code), None)


def build() -> list[dict]:
    _paths()
    from app.extraction import STAGES, extract
    from generator.build import generate
    from generator.models import load_all

    rng = random.Random("incident-history-v1")
    cases = []
    for name, scenario in load_all().items():
        history = scenario.history
        if history is None:
            continue
        for i in range(history.count):
            station = rng.choice(STATIONS)
            disk = f"D-{rng.randrange(20000, 99999)}"
            run = generate(scenario, rng.randrange(10**6), station_id=station, disk_id=disk)
            opened = START + timedelta(minutes=rng.randrange(SPAN_MINUTES))
            resolved = opened + timedelta(minutes=rng.randrange(30, 3 * 24 * 60))
            case_type = scenario.history_case_type
            ticket = case_type == "TICKET"
            teams = history.requester_teams or ([scenario.ticket.team] if scenario.ticket else [])
            cases.append(
                {
                    "type": case_type,
                    "station_id": station,
                    "disk_id": disk,
                    "requester_team": rng.choice(teams) if ticket and teams else None,
                    "alert_code": None if ticket else _alert_code(scenario),
                    "description": history.reports[i % len(history.reports)].format(disk=disk),
                    "failed_stage": scenario.expected.failed_stage,
                    "owner_team": scenario.expected.owner_team,
                    "cause": scenario.expected.cause,
                    "fix": history.fixes[i % len(history.fixes)].format(disk=disk),
                    "fingerprint": extract({s: run.logs[s] for s in STAGES}).fingerprint,
                    "opened_at": opened.isoformat(timespec="minutes"),
                    "resolved_at": resolved.isoformat(timespec="minutes"),
                    # The answer key, for tests and the eval only. Never put in the memory:
                    # a real past case doesn't know which scenario made it.
                    "scenario": name,
                }
            )

    cases.sort(key=lambda case: case["opened_at"])
    for number, case in enumerate(cases, start=1):
        case["case_id"] = f"H-{number:03d}"
    return cases


def render(cases: list[dict]) -> str:
    return "".join(json.dumps(case, sort_keys=True, ensure_ascii=False) + "\n" for case in cases)


if __name__ == "__main__":
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(render(build()))
    print(f"wrote {OUTPUT.relative_to(ROOT)}")
