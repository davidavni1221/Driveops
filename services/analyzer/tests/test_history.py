"""The incident memory's starting history (knowledge/history.jsonl)."""

import json
import sys
from pathlib import Path

import pytest

from app.extraction import STAGES, extract

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import build_history  # noqa: E402

TEAMS = {"Vehicle", "Station Support", "Infrastructure", "Data Engineering"}


@pytest.fixture(scope="module")
def cases():
    return [json.loads(line) for line in build_history.OUTPUT.read_text().splitlines()]


def test_committed_file_is_up_to_date():
    """A changed scenario or extraction must come with a rebuilt history (see the tool)."""
    expected = build_history.render(build_history.build())
    assert build_history.OUTPUT.read_text() == expected, (
        "stale: run python services/analyzer/tools/build_history.py"
    )


def test_sixty_resolved_cases(cases):
    assert len(cases) == 65
    assert len({c["case_id"] for c in cases}) == 65
    assert len({c["disk_id"] for c in cases}) == 65
    for case in cases:
        assert case["owner_team"] in TEAMS
        assert case["type"] in ("TICKET", "ALERT")
        assert case["resolved_at"] > case["opened_at"] >= "2026-10-01"
        assert case["cause"] and case["fix"] and case["fingerprint"]
        assert (case["type"] == "TICKET") == (case["requester_team"] is not None)
        assert (case["type"] == "ALERT") == (case["alert_code"] is not None)


def test_some_faults_were_never_seen(cases, scenarios):
    """Faults without history test the AI's "new problem" answer."""
    seen = {c["scenario"] for c in cases}
    never = {n for n, s in scenarios.items() if s.type != "healthy"} - seen
    assert never == {"gps_sync_lost", "station_clock_skew", "station_reboot", "prompt_injection"}


def test_past_cases_match_a_new_run_of_the_same_fault(cases, generated):
    """The point of the fingerprint: today's run of a fault equals its past cases'."""
    for case in cases:
        run = generated(case["scenario"])
        assert case["fingerprint"] == extract({s: run.logs[s] for s in STAGES}).fingerprint


def test_wording_varies_but_never_names_the_scenario(cases):
    by_scenario: dict[str, set[str]] = {}
    for case in cases:
        by_scenario.setdefault(case["scenario"], set()).add(
            case["description"].split(maxsplit=1)[-1]
        )
        if "_" in case["scenario"]:  # "gibberish" is also a plain word in its ticket text
            assert case["scenario"] not in case["description"] + case["fix"]
    assert all(len(texts) > 1 for texts in by_scenario.values())
