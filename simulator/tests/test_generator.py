import re

import pytest
from pydantic import ValidationError

from generator.build import generate
from generator.models import SENSORS, STAGES, Scenario, load_all

LINE = re.compile(
    r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z (DEBUG|INFO|WARN|ERROR) \[[a-z_]+\] \S.*$"
)


def scenario(**fields) -> Scenario:
    """A small test scenario; any field can be overridden."""
    base = {
        "name": "test",
        "type": "eval",
        "description": "test",
        "expected": {
            "failed_stage": "COPY",
            "evidence": ["x"],
            "owner_team": "Station Support",
            "cause": "a test cause",
            "fix": "a test fix here",
        },
    }
    return Scenario.model_validate(base | fields)


@pytest.fixture(scope="module")
def healthy():
    return generate(load_all()["healthy"], seed=1)


# --- healthy run ---------------------------------------------------------------


def test_every_line_has_the_log_format(healthy):
    for stage in STAGES:
        for line in healthy.logs[stage]:
            assert LINE.match(line), line


def test_each_stage_has_the_requested_length(healthy):
    assert [len(healthy.logs[s]) for s in STAGES] == [3000, 3000, 3000]
    small = generate(load_all()["healthy"], seed=1, lines=500)
    assert [len(small.logs[s]) for s in STAGES] == [500, 500, 500]


def test_healthy_stages_complete_without_errors(healthy):
    for stage in STAGES:
        assert f"{stage.lower()} completed" in healthy.logs[stage][-1]
        assert not any(" ERROR " in line for line in healthy.logs[stage])


def test_manifest_lists_all_sensors(healthy):
    manifest = [line for line in healthy.logs["COPY"] if " MANIFEST " in line]
    assert [re.search(r"sensor=(\w+)", m).group(1) for m in manifest] == list(SENSORS)


def checksums(run, stage):
    return re.findall(r"checksum=(sha256:\w+)", run.text(stage))


def test_healthy_checksums_match_across_stages(healthy):
    copy, upload, pipeline = (checksums(healthy, s) for s in STAGES)
    assert copy == upload == pipeline
    assert len(copy) == 1


def test_timestamps_only_move_forward(healthy):
    stamps = [line[:24] for stage in STAGES for line in healthy.logs[stage]]
    assert stamps == sorted(stamps)


# --- determinism ---------------------------------------------------------------


def test_same_seed_gives_identical_logs():
    s = load_all()["healthy"]
    assert generate(s, seed=7).logs == generate(s, seed=7).logs


def test_different_seed_gives_different_noise():
    s = load_all()["healthy"]
    assert generate(s, seed=7).logs["COPY"] != generate(s, seed=8).logs["COPY"]


# --- outcomes and injection ----------------------------------------------------


def test_injected_lines_land_at_their_position():
    s = scenario(stages={"COPY": {"inject": [{"at": 0.5, "lines": ["ERROR [copy] boom a=1"]}]}})
    log = generate(s, seed=1, lines=1000).logs["COPY"]
    [index] = [i for i, line in enumerate(log) if "boom" in line]
    assert 450 < index < 550
    assert len(log) == 1000


def test_failed_stage_ends_with_error_and_stops_the_run():
    s = scenario(stages={"COPY": {"outcome": "failed", "error_code": "COPY_X"}})
    run = generate(s, seed=1, lines=500)
    assert run.logs["COPY"][-1].endswith("ERROR [copy] copy failed error_code=COPY_X")
    assert not any("completed" in line for line in run.logs["COPY"])
    assert run.logs["UPLOAD"] == run.logs["PIPELINE"] == []


def test_stalled_stage_just_stops():
    timeout = "WARN [upload] request timeout ms=30000"
    s = scenario(
        stages={
            "UPLOAD": {
                "outcome": "stalled",
                "inject": [{"at": 1, "seconds_between": 30, "lines": [timeout]}],
            }
        }
    )
    run = generate(s, seed=1, lines=500)
    assert run.logs["UPLOAD"][-1].endswith(timeout)
    assert not any("upload completed" in line for line in run.logs["UPLOAD"])
    assert run.logs["PIPELINE"] == []


def test_manifest_override_and_checksum_mismatch():
    s = scenario(
        stages={
            "COPY": {"manifest": {"rear_cam": {"files": 0, "bytes": 0}}},
            "UPLOAD": {"checksum_mismatch": True},
        }
    )
    run = generate(s, seed=1, lines=500)
    assert "INFO [copy] MANIFEST sensor=rear_cam files=0 bytes=0" in run.text("COPY")
    assert checksums(run, "COPY") != checksums(run, "UPLOAD")


# --- invalid scenarios are rejected --------------------------------------------


@pytest.mark.parametrize(
    "fields",
    [
        {"stages": {"COPY": {"inject": [{"at": 0.5, "lines": ["no level here"]}]}}},
        {"stages": {"COPY": {"outcome": "failed"}}},  # failed without error_code
        {"stages": {"COPY": {"outcome": "stalled"}, "UPLOAD": {}}},  # after a stop
        {"stages": {"UPLOAD": {"manifest": {"gps": {"files": 1, "bytes": 1}}}}},
        {"stages": {"COPY": {"manifest": {"lidar": {"files": 1, "bytes": 1}}}}},
        {"stages": {"COPY": {"outcom": "failed"}}},  # typo in a key
        {"stages": {"UPLOAD": {"outcome": "stalled"}}},  # stalled without seconds_between
        {"type": "ticket"},  # ticket without ticket text
        {"history": {"count": 2, "reports": ["r"], "fixes": ["f"]}},  # eval: case_type missing
        {"expected": {"failed_stage": "COPY", "evidence": ["x"]}},  # no owner_team, cause, fix
    ],
)
def test_invalid_scenario_is_rejected(fields):
    with pytest.raises(ValidationError):
        scenario(**fields)


def test_disk_id_can_be_overridden():
    run = generate(load_all()["healthy"], seed=1, lines=100, disk_id="D-5555")
    assert run.disk_id == "D-5555"
    assert "disk=D-5555" in run.logs["COPY"][0]
