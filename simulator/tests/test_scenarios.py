"""Checks that run on every scenario file: the logs really contain what the scenario promises."""

import re

import pytest

from generator.build import generate
from generator.models import STAGES, load_all

SCENARIOS = load_all()
FAILURES = [name for name, s in SCENARIOS.items() if s.type != "healthy"]


def test_all_scenarios_exist():
    assert set(SCENARIOS) == {
        "healthy",
        # tickets: a data team found something wrong in the data
        "rear_cam_missing",
        "radar_missing",
        "can_bus_errors",
        "video_jumps",
        "video_cut_pipeline",
        "gibberish",
        "gps_hole",
        "upload_slow",
        # alerts: a stage failed or got stuck
        "upload_no_progress",
        "upload_disk_removed",
        "upload_dns_failure",
        "pipeline_schema_unsupported",
        "pipeline_out_of_memory",
        "pipeline_disk_full",
        # eval only
        "no_space_on_station",
        "gps_sync_lost",
        "upload_403",
        "station_clock_skew",
        "station_reboot",
        "prompt_injection",  # a log line that tries to give the AI orders
    }


@pytest.fixture(scope="module")
def runs():
    return {name: generate(s, seed=1) for name, s in SCENARIOS.items()}


@pytest.mark.parametrize("name", FAILURES)
def test_injected_lines_are_in_their_stage_log(runs, name):
    for stage, plan in SCENARIOS[name].stages.items():
        log = runs[name].logs[stage]
        for injection in plan.inject:
            for line in injection.lines:
                assert any(entry.endswith(f" {line}") for entry in log), (stage, line)


@pytest.mark.parametrize("name", FAILURES)
def test_expected_evidence_is_in_the_logs(runs, name):
    everything = "\n".join(runs[name].text(stage) for stage in STAGES)
    for quote in SCENARIOS[name].expected.evidence:
        assert quote in everything, quote


@pytest.mark.parametrize("name", FAILURES)
def test_root_cause_is_buried_in_completed_stages(runs, name):
    """In a stage that completed, injected lines sit in the middle, not at the edges."""
    for stage, plan in SCENARIOS[name].stages.items():
        if plan.outcome != "completed":
            continue
        log = runs[name].logs[stage]
        for injection in plan.inject:
            index = next(i for i, e in enumerate(log) if e.endswith(f" {injection.lines[0]}"))
            assert 0.05 < index / len(log) < 0.95, (stage, index)


@pytest.mark.parametrize("name", FAILURES)
def test_ruled_out_stages_look_healthy(runs, name):
    for stage in SCENARIOS[name].expected.ruled_out:
        log = runs[name].logs[stage]
        assert f"{stage.lower()} completed" in log[-1], stage
        assert not any(" ERROR " in line for line in log), stage


@pytest.mark.parametrize("name", [n for n, s in SCENARIOS.items() if s.type == "ticket"])
def test_ticket_runs_complete_every_stage(runs, name):
    """Tickets are about runs that look fine; the problem is inside the data."""
    for stage in STAGES:
        assert f"{stage.lower()} completed" in runs[name].logs[stage][-1], stage


@pytest.mark.parametrize("name", [n for n, s in SCENARIOS.items() if s.type == "alert"])
def test_alert_runs_stop_at_a_stage(runs, name):
    stopped = [s for s in STAGES if SCENARIOS[name].plan(s).outcome != "completed"]
    assert len(stopped) == 1
    assert "completed" not in runs[name].logs[stopped[0]][-1]


def test_stopped_upload_never_reaches_the_last_second(runs):
    run = runs["upload_no_progress"]
    uploaded = sum("session=" in line and " t=" in line for line in run.logs["UPLOAD"])
    assert 0 < uploaded < sum(s.seconds for s in run.sessions)


def test_gibberish_checksums_differ(runs):
    sent = re.findall(r"checksum=(\S+)", runs["gibberish"].text("UPLOAD"))
    received = re.findall(r"checksum=(\S+)", runs["gibberish"].text("PIPELINE"))
    assert sent != received


@pytest.mark.parametrize("name", [n for n, s in SCENARIOS.items() if s.type == "ticket"])
def test_ticket_text_is_filled_in(runs, name):
    assert "{" not in runs[name].ticket_text
    assert runs[name].ticket_text.startswith(SCENARIOS[name].disk_id)


def test_same_complaint_two_different_causes(runs):
    """Both lose front camera seconds; only the upload log tells the two causes apart."""
    jumps, cut = runs["video_jumps"], runs["video_cut_pipeline"]
    assert "missing=front_cam:" in jumps.text("UPLOAD")
    assert "empty=front_cam:input_missing" in jumps.text("PIPELINE")
    assert "missing=" not in cut.text("UPLOAD")
    assert "empty=front_cam:decode_failed" in cut.text("PIPELINE")


def test_every_scenario_is_deterministic():
    for scenario in SCENARIOS.values():
        assert generate(scenario, seed=3).logs == generate(scenario, seed=3).logs
