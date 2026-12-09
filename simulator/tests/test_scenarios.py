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
        "rear_cam_missing",
        "video_jumps",
        "gibberish",
        "upload_no_progress",
        "copy_device_removed",
        "pipeline_schema_unsupported",
        "no_space_on_station",
        "gps_sync_lost",
        "upload_403",
        "radar_missing",
        "can_bus_errors",
        "pipeline_out_of_memory",
        "copy_usb_degraded",
        "upload_dns_failure",
        "pipeline_disk_full",
        "station_clock_skew",
        "disk_verify_failed",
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


def test_stopped_stage_never_reaches_its_last_chunk(runs):
    log = runs["upload_no_progress"].text("UPLOAD")
    done, total = map(int, re.findall(r"chunk=(\d+)/(\d+)", log)[-1])
    assert done < total


def test_gibberish_checksums_differ(runs):
    copy = re.findall(r"checksum=(\S+)", runs["gibberish"].text("COPY"))
    upload = re.findall(r"checksum=(\S+)", runs["gibberish"].text("UPLOAD"))
    assert copy != upload


def test_every_scenario_is_deterministic():
    for scenario in SCENARIOS.values():
        assert generate(scenario, seed=3).logs == generate(scenario, seed=3).logs
