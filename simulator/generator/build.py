"""Build one run from a scenario: the three stage logs and the station's events.

Deterministic: the same scenario + seed always gives the same lines and events,
so tests are stable and line numbers cited by the AI never move. All randomness
comes from one random.Random; time starts from a fixed point, never from the clock.
"""

import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from generator.events import Event, stage_events
from generator.models import SENSORS, STAGES, Scenario, Stage, StagePlan
from generator.noise import noise_line

DEFAULT_LINES = 3000
BASE_TIME = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)
DEFAULT_HEADER = {"firmware": "7.3.1", "schema": "4.1"}


@dataclass
class GeneratedRun:
    scenario: str
    seed: int
    run_id: str
    station_id: str
    disk_id: str
    bytes_total: int
    # stage → lines; a stage that never ran has an empty list.
    logs: dict[Stage, list[str]]
    events: list[Event] = field(default_factory=list)

    def text(self, stage: Stage) -> str:
        return "\n".join(self.logs[stage])


@dataclass
class Line:
    """One log line while it is being built."""

    text: str  # "<LEVEL> [<component>] <message>", no timestamp yet
    done: float  # fraction of the stage's bytes done at this line, 0..1
    pause_s: float | None = None  # seconds since the previous line, if not random
    ts: str = ""


@dataclass
class _Context:
    station_id: str
    disk_id: str
    copy_checksum: str
    upload_checksum: str
    manifest: dict[str, tuple[int, int]]  # sensor → (files, bytes)

    @property
    def total_bytes(self) -> int:
        return sum(size for _, size in self.manifest.values())


def generate(
    scenario: Scenario,
    seed: int,
    *,
    lines: int = DEFAULT_LINES,
    station_id: str = "S1",
    disk_id: str | None = None,
) -> GeneratedRun:
    """disk_id: defaults to the scenario's; background runs pass their own."""
    disk_id = disk_id or scenario.disk_id
    # A string seed is hashed the same way on every run and machine.
    rng = random.Random(f"{scenario.name}:{seed}")
    now = BASE_TIME + timedelta(minutes=rng.randrange(600))

    copy_checksum = f"sha256:{rng.getrandbits(64):016x}"
    mismatch = scenario.plan("UPLOAD").checksum_mismatch
    upload_checksum = f"sha256:{rng.getrandbits(64):016x}" if mismatch else copy_checksum
    manifest = _manifest(scenario.plan("COPY"), rng)
    ctx = _Context(station_id, disk_id, copy_checksum, upload_checksum, manifest)

    run = GeneratedRun(
        scenario=scenario.name,
        seed=seed,
        run_id=f"run-{scenario.name}-{seed}",
        station_id=station_id,
        disk_id=disk_id,
        bytes_total=ctx.total_bytes,
        logs={stage: [] for stage in STAGES},
    )

    for stage in STAGES:
        plan = scenario.plan(stage)
        built = _stage_lines(stage, plan, rng, lines, ctx)
        for line in built:
            pause = line.pause_s if line.pause_s is not None else rng.randint(50, 400) / 1000
            now += timedelta(seconds=pause)
            line.ts = now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"
        run.logs[stage] = [f"{line.ts} {line.text}" for line in built]
        run.events += stage_events(run, stage, plan, built, first_seq=len(run.events) + 1)
        if plan.outcome != "completed":
            break  # later stages never start

    return run


def _stage_lines(
    stage: Stage, plan: StagePlan, rng: random.Random, lines: int, ctx: _Context
) -> list[Line]:
    header = _header(stage, plan, ctx)
    footer = _footer(stage, plan, ctx)
    injected = sum(len(inj.lines) for inj in plan.inject)

    body_size = max(lines - len(header) - len(footer) - injected, 0)
    # A stage that stopped never reached its last chunk: the counter ends at ~40-80%.
    total = body_size if plan.outcome == "completed" else int(body_size / rng.uniform(0.4, 0.8))
    body = [Line(noise_line(stage, rng, i, total), (i + 1) / total) for i in range(body_size)]

    # Insert from the last position backwards, so earlier positions don't shift.
    # Injected lines don't move progress: they keep the value of the line before them.
    for inj in sorted(plan.inject, key=lambda i: i.at, reverse=True):
        pos = round(inj.at * len(body))
        done = body[pos - 1].done if pos > 0 else 0.0
        body[pos:pos] = [Line(text, done, inj.seconds_between) for text in inj.lines]

    end = 1.0 if plan.outcome == "completed" else (body[-1].done if body else 0.0)
    return [Line(text, 0.0) for text in header] + body + [Line(text, end) for text in footer]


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


def _footer(stage: Stage, plan: StagePlan, ctx: _Context) -> list[str]:
    comp = stage.lower()
    if plan.outcome == "stalled":
        return []
    if plan.outcome == "failed":
        return [f"ERROR [{comp}] {comp} failed error_code={plan.error_code}"]

    if stage == "COPY":
        manifest = [
            f"INFO [copy] MANIFEST sensor={sensor} files={files} bytes={size}"
            for sensor, (files, size) in ctx.manifest.items()
        ]
        total_files = sum(files for files, _ in ctx.manifest.values())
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


def _manifest(copy_plan: StagePlan, rng: random.Random) -> dict[str, tuple[int, int]]:
    """Files and bytes per sensor; decided up front so events know the total size."""
    manifest = {}
    for sensor in SENSORS:
        if sensor in ("gps", "can"):
            files = rng.randint(1, 4)
            size = files * rng.randint(2_000_000, 9_000_000)
        else:
            files = rng.randint(200, 900)
            size = files * rng.randint(2_000_000, 8_000_000)
        if sensor in copy_plan.manifest:
            files, size = copy_plan.manifest[sensor].files, copy_plan.manifest[sensor].bytes
        manifest[sensor] = (files, size)
    return manifest
