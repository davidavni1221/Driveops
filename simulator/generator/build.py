"""Build the three stage logs of one run from a scenario.

Deterministic: the same scenario + seed always gives the same lines, so tests
are stable and line numbers cited by the AI never move. All randomness comes
from one random.Random; time starts from a fixed point, never from the clock.
"""

import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from generator.models import SENSORS, STAGES, Scenario, Stage, StagePlan
from generator.noise import noise_line

DEFAULT_LINES = 3000
BASE_TIME = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)
DEFAULT_HEADER = {"firmware": "7.3.1", "schema": "4.1"}


@dataclass
class GeneratedRun:
    scenario: str
    seed: int
    station_id: str
    disk_id: str
    # stage → lines; a stage that never ran has an empty list.
    logs: dict[Stage, list[str]]

    def text(self, stage: Stage) -> str:
        return "\n".join(self.logs[stage])


class _Clock:
    """Fake time that moves forward a little on every line."""

    def __init__(self, start: datetime, rng: random.Random):
        self.now = start
        self.rng = rng

    def tick(self) -> str:
        self.now += timedelta(milliseconds=self.rng.randint(50, 400))
        return self.now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{self.now.microsecond // 1000:03d}Z"


@dataclass
class _Context:
    station_id: str
    disk_id: str
    copy_checksum: str
    upload_checksum: str
    total_bytes: int = 0


def generate(
    scenario: Scenario, seed: int, *, lines: int = DEFAULT_LINES, station_id: str = "S1"
) -> GeneratedRun:
    # A string seed is hashed the same way on every run and machine.
    rng = random.Random(f"{scenario.name}:{seed}")
    clock = _Clock(BASE_TIME + timedelta(minutes=rng.randrange(600)), rng)

    copy_checksum = f"sha256:{rng.getrandbits(64):016x}"
    mismatch = scenario.plan("UPLOAD").checksum_mismatch
    upload_checksum = f"sha256:{rng.getrandbits(64):016x}" if mismatch else copy_checksum
    ctx = _Context(station_id, scenario.disk_id, copy_checksum, upload_checksum)

    logs: dict[Stage, list[str]] = {stage: [] for stage in STAGES}
    for stage in STAGES:
        plan = scenario.plan(stage)
        raw = _stage_lines(stage, plan, rng, lines, ctx)
        logs[stage] = [f"{clock.tick()} {line}" for line in raw]
        if plan.outcome != "completed":
            break  # later stages never start

    return GeneratedRun(scenario.name, seed, station_id, scenario.disk_id, logs)


def _stage_lines(
    stage: Stage, plan: StagePlan, rng: random.Random, lines: int, ctx: _Context
) -> list[str]:
    header = _header(stage, plan, ctx)
    footer = _footer(stage, plan, rng, ctx)
    injected = sum(len(inj.lines) for inj in plan.inject)

    body_size = max(lines - len(header) - len(footer) - injected, 0)
    # A stage that stopped never reached its last chunk: the counter ends at ~40-80%.
    total = body_size if plan.outcome == "completed" else int(body_size / rng.uniform(0.4, 0.8))
    body = [noise_line(stage, rng, i, total) for i in range(body_size)]

    # Insert from the last position backwards, so earlier positions don't shift.
    for inj in sorted(plan.inject, key=lambda i: i.at, reverse=True):
        pos = round(inj.at * len(body))
        body[pos:pos] = inj.lines
    return header + body + footer


def _header(stage: Stage, plan: StagePlan, ctx: _Context) -> list[str]:
    comp = stage.lower()
    started = f"INFO [{comp}] {comp} started station={ctx.station_id} disk={ctx.disk_id}"
    if stage == "COPY":
        fields = {**DEFAULT_HEADER, **plan.header}
        info = " ".join(f"{k}={v}" for k, v in fields.items())
        return [started, f"INFO [copy] device header {info}"]
    if stage == "PIPELINE":
        return [started, f"INFO [pipeline] input verified checksum={ctx.upload_checksum}"]
    return [started]


def _footer(stage: Stage, plan: StagePlan, rng: random.Random, ctx: _Context) -> list[str]:
    if plan.outcome == "stalled":
        return []
    if plan.outcome == "failed":
        comp = stage.lower()
        return [f"ERROR [{comp}] {comp} failed error_code={plan.error_code}"]

    if stage == "COPY":
        manifest = []
        total_files = 0
        for sensor in SENSORS:
            files, size = _sensor_files(sensor, rng)
            if sensor in plan.manifest:
                files, size = plan.manifest[sensor].files, plan.manifest[sensor].bytes
            total_files += files
            ctx.total_bytes += size
            manifest.append(f"INFO [copy] MANIFEST sensor={sensor} files={files} bytes={size}")
        return manifest + [
            f"INFO [copy] checksum={ctx.copy_checksum}",
            f"INFO [copy] copy completed files={total_files} bytes={ctx.total_bytes}",
        ]
    if stage == "UPLOAD":
        return [
            f"INFO [upload] checksum={ctx.upload_checksum}",
            f"INFO [upload] upload completed bytes={ctx.total_bytes}",
        ]
    return [f"INFO [pipeline] pipeline completed bytes={ctx.total_bytes}"]


def _sensor_files(sensor: str, rng: random.Random) -> tuple[int, int]:
    if sensor in ("gps", "can"):
        files = rng.randint(1, 4)
        return files, files * rng.randint(2_000_000, 9_000_000)
    files = rng.randint(200, 900)
    return files, files * rng.randint(2_000_000, 8_000_000)
