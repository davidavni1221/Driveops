from datetime import datetime

import pytest

from generator.build import generate
from generator.models import STAGES, load_all

SCENARIOS = load_all()


def run_of(name: str):
    return generate(SCENARIOS[name], seed=1)


def seconds(ts: str) -> float:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_seq_ids_and_time_are_consistent(name):
    run = run_of(name)
    assert [e.seq for e in run.events] == list(range(1, len(run.events) + 1))
    assert len({e.event_id for e in run.events}) == len(run.events)
    assert {e.run_id for e in run.events} == {run.run_id}
    stamps = [e.ts for e in run.events]
    assert stamps == sorted(stamps)


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_every_event_matches_a_log_line(name):
    """Events and logs come from the same lines, so each event ts is in its stage log."""
    run = run_of(name)
    for event in run.events:
        assert any(line.startswith(event.ts) for line in run.logs[event.stage])


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_bytes_done_never_goes_back_within_a_stage(name):
    run = run_of(name)
    for stage in STAGES:
        done = [e.progress.bytes_done for e in run.events if e.stage == stage]
        assert done == sorted(done)


def test_healthy_run_completes_every_stage():
    run = run_of("healthy")
    for stage in STAGES:
        events = [e for e in run.events if e.stage == stage]
        assert events[0].status == "STARTED"
        assert events[-1].status == "COMPLETED"
        assert events[-1].progress.bytes_done == run.bytes_total
        assert {e.status for e in events[1:-1]} == {"IN_PROGRESS"}
        assert len(events) >= 10


def test_failed_stage_reports_error_code_and_reason():
    run = run_of("upload_disk_removed")
    last = run.events[-1]
    assert last.status == "FAILED"
    assert last.stage == "UPLOAD"
    assert last.error_code == "UPLOAD_DISK_REMOVED"
    assert last.message == "read failed errno=ENODEV"
    assert 0 < last.progress.bytes_done < run.bytes_total
    assert not any(e.stage != "UPLOAD" for e in run.events)


def test_stalled_upload_keeps_reporting_without_progress():
    """What the stall detector (milestone 3) must catch: reports continue, bytes don't."""
    run = run_of("upload_no_progress")
    upload = [e for e in run.events if e.stage == "UPLOAD"]
    assert upload[-1].status == "IN_PROGRESS"  # no COMPLETED or FAILED

    flat = [e for e in upload if e.progress.bytes_done == upload[-1].progress.bytes_done]
    assert len(flat) >= 5
    assert flat[-1].message == "destination not responding retries=2"
    # More than the 60 s threshold passes between the first and last flat report.
    assert seconds(flat[-1].ts) - seconds(flat[0].ts) > 60
    assert 0 < upload[-1].progress.bytes_done < run.bytes_total


def test_retry_lines_are_30_seconds_apart_in_the_log():
    log = run_of("upload_no_progress").logs["UPLOAD"]
    timeouts = [seconds(line[:24]) for line in log if "request timeout" in line]
    gaps = [b - a for a, b in zip(timeouts, timeouts[1:], strict=False)]
    assert all(gap == pytest.approx(60, abs=0.01) for gap in gaps)  # timeout, retry, timeout


def test_events_are_deterministic():
    s = SCENARIOS["gibberish"]
    assert generate(s, seed=5).events == generate(s, seed=5).events
