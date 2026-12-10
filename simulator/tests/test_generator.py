import re
from datetime import datetime

import pytest
from pydantic import ValidationError

from generator.build import generate
from generator.models import SENSORS, STAGES, Scenario, load_all

LINE = re.compile(
    r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z (DEBUG|INFO|WARN|ERROR) \[[a-z_]+\] \S.*$"
)
SECOND = re.compile(r"session=(\d) t=(\d\d:\d\d:\d\d) ")


def scenario(**fields) -> Scenario:
    """A small test scenario; any field can be overridden."""
    base = {
        "name": "test",
        "type": "eval",
        "description": "test",
        "expected": {
            "failed_stage": "UPLOAD",
            "evidence": ["x"],
            "owner_team": "Station Support",
            "cause": "a test cause",
            "fix": "a test fix here",
        },
    }
    return Scenario.model_validate(base | fields)


def seconds_of(log: list[str]) -> list[tuple[str, str]]:
    """(session, drive time) of every per-second line, in order."""
    return [m.groups() for line in log if (m := SECOND.search(line))]


@pytest.fixture(scope="module")
def healthy():
    return generate(load_all()["healthy"], seed=1)


# --- healthy run ---------------------------------------------------------------


def test_every_line_has_the_log_format(healthy):
    for stage in STAGES:
        for line in healthy.logs[stage]:
            assert LINE.match(line), line


def test_one_line_per_second_of_driving_in_both_logs(healthy):
    upload, pipeline = (seconds_of(healthy.logs[s]) for s in STAGES)
    assert upload == pipeline  # same seconds, same order: the logs can be compared line by line
    assert len(upload) == sum(s.seconds for s in healthy.sessions)
    assert 2900 <= len(upload) <= 3100


def test_a_disk_has_one_to_three_sessions():
    counts = {len(generate(load_all()["healthy"], seed=n, lines=200).sessions) for n in range(30)}
    assert counts == {1, 2, 3}


def test_sessions_follow_each_other_in_drive_time(healthy):
    for before, after in zip(healthy.sessions, healthy.sessions[1:], strict=False):
        assert after.start > before.start
    times = [t for _, t in seconds_of(healthy.logs["UPLOAD"])]
    assert times[0] == healthy.sessions[0].start.strftime("%H:%M:%S")


def test_healthy_stages_complete_without_errors_or_gaps(healthy):
    for stage in STAGES:
        log = healthy.logs[stage]
        assert f"{stage.lower()} completed" in log[-1]
        assert not any(" ERROR " in line for line in log)
        assert not any("missing=" in line or "empty=" in line for line in log)


def test_manifest_lists_all_sensors(healthy):
    manifest = [line for line in healthy.logs["UPLOAD"] if " MANIFEST " in line]
    assert [re.search(r"sensor=(\w+)", m).group(1) for m in manifest] == list(SENSORS)
    assert not any("files=0 " in m for m in manifest)


def checksums(run, stage):
    return re.findall(r"checksum=(sha256:\w+)", run.text(stage))


def test_pipeline_received_what_the_station_sent(healthy):
    assert checksums(healthy, "UPLOAD") == checksums(healthy, "PIPELINE")
    assert len(checksums(healthy, "UPLOAD")) == 1


def test_timestamps_only_move_forward(healthy):
    stamps = [line[:24] for stage in STAGES for line in healthy.logs[stage]]
    assert stamps == sorted(stamps)


# --- determinism ---------------------------------------------------------------


def test_same_seed_gives_identical_logs():
    s = load_all()["healthy"]
    assert generate(s, seed=7).logs == generate(s, seed=7).logs


def test_different_seed_gives_different_logs():
    s = load_all()["healthy"]
    assert generate(s, seed=7).logs["UPLOAD"] != generate(s, seed=8).logs["UPLOAD"]


# --- gaps: where data was lost -----------------------------------------------------


def lost_lines(run, stage, word):
    return [line for line in run.logs[stage] if word in line]


def test_upload_gap_shows_in_both_logs_at_the_same_seconds():
    s = scenario(
        sessions=2,
        stages={
            "UPLOAD": {
                "gaps": [
                    {
                        "sensor": "front_cam",
                        "session": 2,
                        "at": 0.5,
                        "seconds": 10,
                        "reason": "unreadable",
                    }
                ]
            }
        },
    )
    run = generate(s, seed=1, lines=400)
    upload = lost_lines(run, "UPLOAD", "missing=front_cam:unreadable")
    pipeline = lost_lines(run, "PIPELINE", "empty=front_cam:input_missing")
    assert len(upload) == len(pipeline) == 10
    assert seconds_of(upload) == seconds_of(pipeline)
    assert {session for session, _ in seconds_of(upload)} == {"2"}
    assert all(" WARN " in line and "sensors=6/7" in line for line in upload)


def test_pipeline_gap_leaves_the_upload_clean():
    s = scenario(
        stages={
            "PIPELINE": {
                "gaps": [{"sensor": "gps", "at": 0.2, "seconds": 5, "reason": "sync_failed"}]
            }
        }
    )
    run = generate(s, seed=1, lines=300)
    assert len(lost_lines(run, "PIPELINE", "empty=gps:sync_failed")) == 5
    assert lost_lines(run, "UPLOAD", "missing=") == []


def test_a_sensor_missing_everywhere_has_an_empty_manifest():
    s = scenario(stages={"UPLOAD": {"gaps": [{"sensor": "rear_cam", "reason": "not_on_disk"}]}})
    run = generate(s, seed=1, lines=300)
    assert "INFO [upload] MANIFEST sensor=rear_cam files=0 bytes=0" in run.text("UPLOAD")
    per_second = seconds_of(run.logs["UPLOAD"])
    assert len(lost_lines(run, "UPLOAD", "missing=rear_cam:not_on_disk")) == len(per_second)


def test_ticket_text_points_at_the_gap():
    run = generate(load_all()["video_jumps"], seed=1)
    session = run.sessions[1]
    first = round(0.42 * session.seconds)
    assert run.ticket_text == (
        "D-2077 — the front camera video freezes and jumps in session 2 "
        f"around {session.clock(first)[:5]}."
    )


# --- outcomes and injection ----------------------------------------------------


def test_injected_lines_land_in_their_session():
    s = scenario(
        sessions=3,
        stages={
            "UPLOAD": {"inject": [{"session": 2, "at": 0.5, "lines": ["ERROR [upload] boom a=1"]}]}
        },
    )
    log = generate(s, seed=1, lines=900).logs["UPLOAD"]
    [index] = [i for i, line in enumerate(log) if "boom" in line]
    before, after = seconds_of(log[:index])[-1], seconds_of(log[index:])[0]
    assert before[0] == after[0] == "2"


def test_failed_upload_stops_at_its_injection_and_skips_the_pipeline():
    s = scenario(
        sessions=3,
        stages={
            "UPLOAD": {
                "outcome": "failed",
                "error_code": "UPLOAD_X",
                "inject": [{"session": 2, "at": 0.5, "lines": ["ERROR [upload] device gone"]}],
            }
        },
    )
    run = generate(s, seed=1, lines=600)
    log = run.logs["UPLOAD"]
    assert log[-1].endswith("ERROR [upload] upload failed error_code=UPLOAD_X")
    assert log[-2].endswith("ERROR [upload] device gone")
    assert {session for session, _ in seconds_of(log)} == {"1", "2"}  # session 3 never started
    assert run.logs["PIPELINE"] == []


def test_stalled_stage_just_stops():
    timeout = "WARN [upload] request timeout ms=30000"
    s = scenario(
        stages={
            "UPLOAD": {
                "outcome": "stalled",
                "inject": [{"at": 0.7, "seconds_between": 30, "lines": [timeout]}],
            }
        }
    )
    run = generate(s, seed=1, lines=300)
    assert run.logs["UPLOAD"][-1].endswith(timeout)
    assert not any("upload completed" in line for line in run.logs["UPLOAD"])
    assert run.logs["PIPELINE"] == []


def test_header_override_and_checksum_mismatch():
    s = scenario(stages={"UPLOAD": {"header": {"firmware": "9.9.9"}, "checksum_mismatch": True}})
    run = generate(s, seed=1, lines=100)
    assert "disk header firmware=9.9.9 schema=4.1" in run.text("UPLOAD")
    assert checksums(run, "UPLOAD") != checksums(run, "PIPELINE")


# --- invalid scenarios are rejected --------------------------------------------


@pytest.mark.parametrize(
    "fields",
    [
        {"stages": {"UPLOAD": {"inject": [{"at": 0.5, "lines": ["no level here"]}]}}},
        {
            "stages": {
                "UPLOAD": {"outcome": "failed", "inject": [{"at": 1, "lines": ["ERROR [u] x"]}]}
            }
        },
        {"stages": {"UPLOAD": {"outcome": "failed", "error_code": "X"}}},  # where does it stop?
        {
            "stages": {
                "UPLOAD": {
                    "outcome": "stalled",
                    "inject": [{"at": 1, "seconds_between": 1, "lines": ["WARN [u] x"]}],
                },
                "PIPELINE": {},  # listed after a stop
            }
        },
        {"stages": {"PIPELINE": {"header": {"firmware": "1"}}}},
        {"stages": {"UPLOAD": {"gaps": [{"sensor": "lidar", "reason": "x"}]}}},
        {"stages": {"UPLOAD": {"gaps": [{"sensor": "gps", "reason": "Not Snake"}]}}},
        {"stages": {"COPY": {}}},  # the station only uploads
        {"stages": {"UPLOAD": {"outcom": "failed"}}},  # typo in a key
        {
            "stages": {
                "UPLOAD": {"outcome": "stalled", "inject": [{"at": 1, "lines": ["WARN [u] x"]}]}
            }
        },
        {
            "sessions": 1,
            "stages": {"UPLOAD": {"inject": [{"session": 2, "at": 0, "lines": ["WARN [u] x"]}]}},
        },
        {"sessions": 4},
        {"type": "ticket"},  # ticket without ticket text
        {"history": {"count": 2, "reports": ["r"], "fixes": ["f"]}},  # eval: case_type missing
        {"expected": {"failed_stage": "COPY", "evidence": ["x"]}},  # no COPY; no owner, cause, fix
    ],
)
def test_invalid_scenario_is_rejected(fields):
    with pytest.raises(ValidationError):
        scenario(**fields)


def test_disk_id_can_be_overridden():
    run = generate(load_all()["healthy"], seed=1, lines=100, disk_id="D-5555")
    assert run.disk_id == "D-5555"
    assert "disk=D-5555" in run.logs["UPLOAD"][0]


def test_a_slow_stage_takes_longer_but_has_the_same_lines():
    def span(run):
        log = run.logs["UPLOAD"]
        return datetime.fromisoformat(log[-1][:23]) - datetime.fromisoformat(log[0][:23])

    s = scenario(stages={"UPLOAD": {"slow_factor": 20}})
    slow, usual = generate(s, seed=1, lines=300), generate(scenario(), seed=1, lines=300)
    assert span(slow) > 10 * span(usual)

    def text(run):
        return [line[24:] for line in run.logs["UPLOAD"]]

    assert text(slow) == text(usual)
