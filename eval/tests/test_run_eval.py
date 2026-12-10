"""The eval's scoring: pure code, checked here without any model or server."""

import pytest
from run_eval import EVAL_TICKETS, cited, cost, first_user, score, table, will_alert

from generator.models import load_all

SCENARIOS = load_all()
EXPECTED = {
    "failed_stage": "UPLOAD",
    "owner_team": "Station Support",
    "evidence": ["read retry sector=88412160", "missing=front_cam:unreadable"],
    "ruled_out": ["PIPELINE"],
}


def analysis(**changes) -> dict:
    output = {
        "failed_stage": "UPLOAD",
        "suggested_owner": {"team": "Station Support", "reason": "disk"},
        "evidence": [
            {
                "stage": "UPLOAD",
                "line": 10,
                "quote": "WARN [upload] read retry sector=88412160 attempt=3",
            }
        ],
        "ruled_out": [{"stage": "PIPELINE", "reason": "input_missing"}],
    }
    status = changes.pop("status", "VALIDATED")
    return {"status": status, "output": output | changes}


def test_a_right_answer_passes():
    result = score(EXPECTED, analysis())
    assert result == {
        "valid": True,
        "stage": True,
        "owner": True,
        "evidence": True,
        "ruled_out": True,
        "passed": True,
    }


@pytest.mark.parametrize(
    ("changes", "failed"),
    [
        ({"failed_stage": "PIPELINE"}, "stage"),
        ({"suggested_owner": {"team": "Data Engineering", "reason": "x"}}, "owner"),
        ({"evidence": [{"stage": "UPLOAD", "line": 3, "quote": "heartbeat"}]}, "evidence"),
        ({"status": "REJECTED"}, "valid"),
    ],
)
def test_each_check_can_fail_the_answer(changes, failed):
    result = score(EXPECTED, analysis(**changes))
    assert result[failed] is False and result["passed"] is False


def test_a_missing_ruled_out_stage_is_reported_but_does_not_fail():
    result = score(EXPECTED, analysis(ruled_out=[]))
    assert result["ruled_out"] is False and result["passed"] is True


def test_a_shorter_quote_still_counts_if_it_is_part_of_the_expected_text():
    assert cited(
        "missing=front_cam:unreadable", ["sensors=6/7 kb=4100 missing=front_cam:unreadable"]
    )
    assert cited("missing=front_cam:unreadable", ["front_cam:unreadable"])
    assert not cited("missing=front_cam:unreadable", ["front_cam"])  # too short to mean anything


def test_cost_uses_sonnet_prices():
    assert cost({"input_tokens": 1_000_000, "output_tokens": 100_000}) == pytest.approx(3.0)
    assert cost({}) == 0


def test_table_counts_passes_and_shows_errors():
    rows = [
        {
            "scenario": "a",
            "expected_stage": "UPLOAD",
            "expected_owner": "X",
            "answer": "UPLOAD / X",
            "score": {
                "passed": True,
                "stage": True,
                "owner": True,
                "evidence": True,
                "ruled_out": True,
                "valid": True,
            },
            "seconds": 12,
            "cost": 0.02,
        },
        {
            "scenario": "b",
            "expected_stage": "PIPELINE",
            "expected_owner": "Y",
            "error": "AI_UNAVAILABLE",
        },
    ]
    text = table(rows)
    assert "**Passed: 1 / 2**" in text and "AI_UNAVAILABLE" in text and "$0.02" in text


def test_first_user():
    assert first_user("dana:pw1, eli:pw2") == ("dana", "pw1")
    with pytest.raises(SystemExit):
        first_user("")


def test_every_fault_scenario_gets_a_case():
    """Tickets open themselves, failures raise alerts, the rest get an eval ticket."""
    for name, scenario in SCENARIOS.items():
        if scenario.type == "healthy":
            continue
        assert scenario.ticket or will_alert(scenario) or name in EVAL_TICKETS, name
    assert will_alert(SCENARIOS["upload_no_progress"])  # stalled, no error code
    assert not will_alert(SCENARIOS["video_jumps"])


def test_eval_tickets_describe_the_symptom_not_the_cause():
    """A ticket that names the cause would hand the AI the answer."""
    for name, text in EVAL_TICKETS.items():
        assert name in SCENARIOS and "{disk}" in text
        assert not {"sync", "clock", "sector", "skew", "pipeline", "upload"} & set(
            text.lower().replace(".", " ").split()
        ), name
