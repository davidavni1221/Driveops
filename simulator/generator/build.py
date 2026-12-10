"""Build one run from a scenario: the two stage logs and the station's events.

Both logs have one line per second of driving, keyed by session and drive time:

    upload:   session=2 t=12:04:10 sensors=6/7 kb=41230 missing=front_cam:unreadable
    pipeline: session=2 t=12:04:10 out=6/7 frames=90 empty=front_cam:input_missing

so a person (or the Analyzer) can put the two side by side and see where data was
lost: already in the upload, or only in the pipeline.

Deterministic: the same scenario + seed always gives the same lines and events,
so tests are stable and line numbers cited by the AI never move. All randomness
comes from one random.Random; time starts from a fixed point, never from the clock.
"""

import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from generator.events import Event, stage_events
from generator.models import SENSORS, STAGES, Gap, Injection, Scenario, Stage, StagePlan
from generator.noise import noise_line

DEFAULT_SECONDS = 3000  # seconds of driving on the disk = per-second lines in each log
NOISE_RATE = 0.08  # chance of a routine line (heartbeat, throughput) between two seconds
BASE_TIME = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)  # the upload starts around here
DRIVE_DAY = datetime(2026, 12, 11, 6, 0, tzinfo=UTC)  # the drives were the day before
DEFAULT_HEADER = {"firmware": "7.3.1", "schema": "4.1"}

# Data each sensor records per second, and how many seconds go into one file.
RATE_KB = {
    "front_cam": 1400,
    "rear_cam": 1400,
    "left_cam": 1100,
    "right_cam": 1100,
    "radar": 300,
    "gps": 2,
    "can": 20,
}
FILE_SECONDS = {"gps": 600, "can": 600}  # others: one file per 10 s
CAMERAS = ("front_cam", "rear_cam", "left_cam", "right_cam")
FRAMES_PER_CAMERA = 30

# (session, second index) → {sensor: reason}
Lost = dict[tuple[int, int], dict[str, str]]


@dataclass
class Session:
    number: int
    start: datetime  # drive time of the first second
    seconds: int

    def clock(self, second: int) -> str:
        return (self.start + timedelta(seconds=second)).strftime("%H:%M:%S")


@dataclass
class GeneratedRun:
    scenario: str
    seed: int
    run_id: str
    station_id: str
    disk_id: str
    bytes_total: int
    sessions: list[Session]
    # stage → lines; a stage that never ran has an empty list.
    logs: dict[Stage, list[str]]
    events: list[Event] = field(default_factory=list)
    # The ticket a data team sends, with {session} and {time} filled in. None: no ticket.
    ticket_text: str | None = None

    def text(self, stage: Stage) -> str:
        return "\n".join(self.logs[stage])


@dataclass
class Line:
    """One log line while it is being built."""

    text: str  # "<LEVEL> [<component>] <message>", no timestamp yet
    done: float  # fraction of the drive's seconds handled at this line, 0..1
    pause_s: float | None = None  # seconds since the previous line, if not random
    ts: str = ""


@dataclass
class _Context:
    station_id: str
    disk_id: str
    sessions: list[Session]
    lost: dict[Stage, Lost]
    source_checksum: str
    input_checksum: str  # what the pipeline received; differs on a bad upload
    header: dict[str, str]

    @property
    def total_seconds(self) -> int:
        return sum(s.seconds for s in self.sessions)

    def manifest(self) -> dict[str, tuple[int, int]]:
        """sensor → (files, bytes) uploaded: every second not lost in the upload."""
        result = {}
        for sensor in SENSORS:
            lost = sum(sensor in m for m in self.lost["UPLOAD"].values())
            present = self.total_seconds - lost
            per_file = FILE_SECONDS.get(sensor, 10)
            files = -(-present // per_file)  # round up
            result[sensor] = (files, present * RATE_KB[sensor] * 1024)
        return result


def generate(
    scenario: Scenario,
    seed: int,
    *,
    lines: int = DEFAULT_SECONDS,
    station_id: str = "S1",
    disk_id: str | None = None,
) -> GeneratedRun:
    """lines: seconds of driving on the disk, so roughly the length of each log.
    disk_id: defaults to the scenario's; background runs pass their own."""
    disk_id = disk_id or scenario.disk_id
    # A string seed is hashed the same way on every run and machine.
    rng = random.Random(f"{scenario.name}:{seed}")
    now = BASE_TIME + timedelta(minutes=rng.randrange(600))

    sessions = _sessions(scenario, rng, lines)
    upload_lost = _lost(scenario.plan("UPLOAD").gaps, sessions)
    pipeline_lost = _lost(scenario.plan("PIPELINE").gaps, sessions)
    # The pipeline only gets what was uploaded: a second lost upstream is empty here too.
    for key, sensors in upload_lost.items():
        pipeline_lost.setdefault(key, {}).update(dict.fromkeys(sensors, "input_missing"))

    source_checksum = f"sha256:{rng.getrandbits(64):016x}"
    mismatch = scenario.plan("UPLOAD").checksum_mismatch
    input_checksum = f"sha256:{rng.getrandbits(64):016x}" if mismatch else source_checksum
    ctx = _Context(
        station_id,
        disk_id,
        sessions,
        {"UPLOAD": upload_lost, "PIPELINE": pipeline_lost},
        source_checksum,
        input_checksum,
        {**DEFAULT_HEADER, **scenario.plan("UPLOAD").header},
    )

    run = GeneratedRun(
        scenario=scenario.name,
        seed=seed,
        run_id=f"run-{scenario.name}-{seed}",
        station_id=station_id,
        disk_id=disk_id,
        bytes_total=sum(size for _, size in ctx.manifest().values()),
        sessions=sessions,
        logs={stage: [] for stage in STAGES},
        ticket_text=_ticket_text(scenario, sessions),
    )

    for stage in STAGES:
        plan = scenario.plan(stage)
        built = _stage_lines(stage, plan, rng, ctx)
        for line in built:
            usual = rng.randint(50, 400) / 1000 * plan.slow_factor
            pause = line.pause_s if line.pause_s is not None else usual
            now += timedelta(seconds=pause)
            line.ts = now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"
        run.logs[stage] = [f"{line.ts} {line.text}" for line in built]
        run.events += stage_events(run, stage, plan, built, first_seq=len(run.events) + 1)
        if plan.outcome != "completed":
            break  # the pipeline never starts

    return run


def _sessions(scenario: Scenario, rng: random.Random, seconds: int) -> list[Session]:
    """1-3 drives sharing the disk's seconds, an hour or so apart on the same day."""
    count = scenario.sessions or rng.randint(scenario.sessions_used(), 3)
    weights = [rng.uniform(0.6, 1.4) for _ in range(count)]
    start = DRIVE_DAY + timedelta(minutes=rng.randrange(120))
    sessions = []
    for number, weight in enumerate(weights, start=1):
        length = max(20, round(seconds * weight / sum(weights)))
        sessions.append(Session(number, start, length))
        start += timedelta(seconds=length, minutes=rng.randint(20, 90))
    return sessions


def _gap_range(gap: Gap, session: Session) -> range:
    first = min(round(gap.at * session.seconds), session.seconds - 1)
    last = session.seconds if gap.seconds is None else min(first + gap.seconds, session.seconds)
    return range(first, last)


def _lost(gaps: list[Gap], sessions: list[Session]) -> Lost:
    lost: Lost = {}
    for gap in gaps:
        for session in sessions:
            if gap.session in (None, session.number):
                for second in _gap_range(gap, session):
                    lost.setdefault((session.number, second), {})[gap.sensor] = gap.reason
    return lost


def _ticket_text(scenario: Scenario, sessions: list[Session]) -> str | None:
    """Fill {session} and {time} with where the first gap starts (else the first injection)."""
    if scenario.ticket is None:
        return None
    gaps = scenario.plan("UPLOAD").gaps + scenario.plan("PIPELINE").gaps
    injections = scenario.plan("UPLOAD").inject + scenario.plan("PIPELINE").inject
    if gaps:
        session = sessions[(gaps[0].session or 1) - 1]
        second = _gap_range(gaps[0], session).start
    elif injections:
        session = sessions[injections[0].session - 1]
        second = round(injections[0].at * session.seconds)
    else:
        session, second = sessions[0], 0
    text = scenario.ticket.text.replace("{session}", str(session.number))
    return text.replace("{time}", session.clock(min(second, session.seconds - 1))[:5])


def _stage_lines(stage: Stage, plan: StagePlan, rng: random.Random, ctx: _Context) -> list[Line]:
    comp = stage.lower()
    total = ctx.total_seconds
    stop = plan.stop()

    # Injections by (session, slot): slot n comes right before second n, slot = end after it.
    slots: dict[tuple[int, int], list[Injection]] = {}
    for inj in sorted(plan.inject, key=lambda i: i.at):
        session = ctx.sessions[inj.session - 1]
        slots.setdefault((inj.session, round(inj.at * session.seconds)), []).append(inj)

    lines = [Line(text, 0.0) for text in _header(stage, ctx)]
    handled = 0
    for session in ctx.sessions:
        done = handled / total
        lines.append(
            Line(
                f"INFO [{comp}] session={session.number} started "
                f"drive_start={session.start.strftime('%Y-%m-%dT%H:%M:%SZ')} "
                f"duration_s={session.seconds}",
                done,
            )
        )
        for second in range(session.seconds + 1):
            for inj in slots.get((session.number, second), []):
                lines += [Line(text, handled / total, inj.seconds_between) for text in inj.lines]
                if inj is stop:
                    # A failed stage ends with its error; a stalled one just goes quiet.
                    lines += [Line(text, handled / total) for text in _failure(stage, plan)]
                    return lines
            if second == session.seconds:
                break
            if rng.random() < NOISE_RATE:
                lines.append(Line(noise_line(stage, rng), handled / total))
            missing = ctx.lost[stage].get((session.number, second), {})
            handled += 1
            lines.append(Line(_second(stage, session, second, missing, rng), handled / total))
        lines.append(
            Line(
                f"INFO [{comp}] session={session.number} done seconds={session.seconds}",
                handled / total,
            )
        )

    return lines + [Line(text, 1.0) for text in _footer(stage, ctx)]


def _second(
    stage: Stage, session: Session, second: int, missing: dict[str, str], rng: random.Random
) -> str:
    """The line for one second of driving: what was uploaded / what was produced."""
    where = f"session={session.number} t={session.clock(second)}"
    present = [s for s in SENSORS if s not in missing]
    lost = ",".join(f"{sensor}:{reason}" for sensor, reason in missing.items())
    level = "WARN" if missing else "DEBUG"

    if stage == "UPLOAD":
        kb = round(sum(RATE_KB[s] for s in present) * rng.uniform(0.9, 1.1))
        text = f"{level} [upload] {where} sensors={len(present)}/{len(SENSORS)} kb={kb}"
        return f"{text} missing={lost}" if missing else text

    frames = FRAMES_PER_CAMERA * sum(s in CAMERAS for s in present)
    text = f"{level} [pipeline] {where} out={len(present)}/{len(SENSORS)} frames={frames}"
    return f"{text} empty={lost}" if missing else text


def _header(stage: Stage, ctx: _Context) -> list[str]:
    comp = stage.lower()
    started = f"INFO [{comp}] {comp} started station={ctx.station_id} disk={ctx.disk_id}"
    if stage == "UPLOAD":
        info = " ".join(f"{k}={v}" for k, v in ctx.header.items())
        return [started, f"INFO [upload] disk header {info} sessions={len(ctx.sessions)}"]
    return [started, f"INFO [pipeline] input checksum={ctx.input_checksum}"]


def _failure(stage: Stage, plan: StagePlan) -> list[str]:
    if plan.outcome == "failed":
        comp = stage.lower()
        return [f"ERROR [{comp}] {comp} failed error_code={plan.error_code}"]
    return []  # stalled: no last word


def _footer(stage: Stage, ctx: _Context) -> list[str]:
    manifest = ctx.manifest()
    total_bytes = sum(size for _, size in manifest.values())
    done = f"sessions={len(ctx.sessions)} seconds={ctx.total_seconds} bytes={total_bytes}"
    if stage == "UPLOAD":
        listing = [
            f"INFO [upload] MANIFEST sensor={sensor} files={files} bytes={size}"
            for sensor, (files, size) in manifest.items()
        ]
        return listing + [
            f"INFO [upload] checksum={ctx.source_checksum}",
            f"INFO [upload] upload completed {done}",
        ]
    return [f"INFO [pipeline] pipeline completed {done}"]
