"""Step 1 of an investigation: turn thousands of noisy log lines into something to reason about.

Pure code, no AI. Two logs, UPLOAD and PIPELINE, each with one line per second of
driving keyed by session and drive time ("session=2 t=12:04:10"). Three outputs:
- facts: what code can measure for sure (sessions, manifest, checksums, completed or
  not, time gaps, and the ranges of seconds where a sensor is missing in each log).
  The cross-check compares the two logs for every range: was the data already lost
  in the upload, or did the pipeline lose it? That is the question most tickets ask.
- excerpts: the ~200 lines worth reading, each with its stage and line number, so the
  AI can cite them and the validator can check every citation.
- fingerprint: a short set of tokens describing the fault (error codes, lost sensors,
  rare warning templates). The same fault on another disk or station gives the same
  fingerprint, so past cases can be matched exactly, not only by similar wording.

Logs are untrusted input: a line that doesn't match the format is kept as plain text,
never dropped and never executed.
"""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property

from pydantic import BaseModel

STAGES = ("UPLOAD", "PIPELINE")
MAX_EXCERPT_LINES = 200
CONTEXT = 3  # lines before and after a WARN/ERROR line
TAIL = 20  # last lines of a stage that did not finish
RARE = 3  # a message template seen at most this often in a stage is "rare"
GAP_SECONDS = 5.0  # normal lines are < 1 s apart; a longer silence is a fact
DERIVED = "input_missing"  # the pipeline never got these seconds: a symptom, not a cause

LINE = re.compile(r"^(\S+) (DEBUG|INFO|WARN|ERROR) \[([\w-]+)\] (.*)$")
# The line for one second of driving, in either log.
SECOND = re.compile(r"^session=(\d+) t=(\d\d:\d\d:\d\d) (?:sensors|out)=\d+/\d+\b")
LOST = re.compile(r"\b(?:missing|empty)=(\S+)")
# Lines that make up the run's structure. Always kept: they are the facts' evidence.
STRUCTURAL = re.compile(
    r"\b(started station=|disk header |MANIFEST |checksum=|completed\b|failed error_code=|"
    r"session=\d+ (?:started|done) )"
)


@dataclass(frozen=True)
class LogLine:
    stage: str
    line_no: int
    text: str
    ts: datetime | None
    level: str  # DEBUG | INFO | WARN | ERROR | ? (unparsable line)
    component: str
    message: str

    @property
    def template(self) -> str:
        return template(self.message)

    @cached_property
    def second(self) -> tuple[int, str] | None:
        """(session, drive time) if this is a per-second line."""
        match = SECOND.match(self.message)
        return (int(match.group(1)), match.group(2)) if match else None

    @cached_property
    def lost(self) -> dict[str, str]:
        """sensor → reason, for the sensors this per-second line says are missing."""
        match = LOST.search(self.message)
        if self.second is None or match is None:
            return {}
        pairs = (item.partition(":") for item in match.group(1).split(","))
        return {sensor: reason for sensor, _, reason in pairs if sensor}


def template(message: str) -> str:
    """The message with its changing parts removed: "offset=12" → "offset=#".
    Digits glued to letters are part of a name and stay ("sha256", "sdb1")."""
    message = re.sub(r"sha256:\w+", "sha256:#", message)
    return re.sub(r"\b\d+", "#", message)


def parse(stage: str, lines: list[str]) -> list[LogLine]:
    parsed = []
    for number, text in enumerate(lines, start=1):
        match = LINE.match(text)
        if match is None:
            parsed.append(LogLine(stage, number, text, None, "?", "", text))
            continue
        ts_text, level, component, message = match.groups()
        try:
            ts = datetime.fromisoformat(ts_text)
        except ValueError:
            ts = None
        parsed.append(LogLine(stage, number, text, ts, level, component, message))
    return parsed


# --- the result -------------------------------------------------------------------


class Gap(BaseModel):
    seconds: float
    line: int  # the first line after the silence


class RoutineWarning(BaseModel):
    """A WARN that repeats through the log (e.g. slow ack): summarized, not excerpted."""

    template: str
    count: int
    first_line: int
    last_line: int


class StageFacts(BaseModel):
    ran: bool
    total_lines: int
    completed: bool
    failed_error_code: str | None
    first_ts: str | None
    last_ts: str | None
    checksum: str | None
    seconds_logged: int  # per-second lines: how much of the drive this stage handled
    last_second: str | None  # "session=2 t=12:04:10": where a stopped stage stopped
    warn_count: int
    error_count: int
    longest_gap: Gap | None
    routine_warnings: list[RoutineWarning]


class Session(BaseModel):
    session: int
    drive_start: str
    seconds: int
    line: int


class SensorManifest(BaseModel):
    files: int
    bytes: int
    line: int


class LostRange(BaseModel):
    """Consecutive seconds in which one sensor is missing in one log."""

    stage: str
    sensor: str
    reason: str
    session: int
    from_t: str
    to_t: str
    seconds: int
    first_line: int
    last_line: int


class CrossCheck(BaseModel):
    """One range the pipeline lost, compared with the upload log for the same seconds."""

    sensor: str
    session: int
    from_t: str
    to_t: str
    seconds: int
    pipeline_reason: str
    # UPLOAD: the pipeline never got these seconds. PIPELINE: they were uploaded fine.
    lost_in: str
    upload_reason: str | None  # why the upload is missing them, when lost_in=UPLOAD
    upload_lines: list[int]  # first and last line of the matching upload range


class Facts(BaseModel):
    stages: dict[str, StageFacts]
    device_header: dict[str, str]
    sessions: list[Session]
    manifest: dict[str, SensorManifest]
    empty_sensors: list[str]
    checksums_match: bool | None  # None: fewer than two checksums to compare
    unfinished_stages: list[str]  # ran but has no completion line
    lost: list[LostRange]
    cross_check: list[CrossCheck]


class Excerpt(BaseModel):
    stage: str
    line: int
    text: str


class Extraction(BaseModel):
    facts: Facts
    excerpts: list[Excerpt]
    fingerprint: list[str]
    total_lines: int


# --- extraction -------------------------------------------------------------------


def extract(logs: dict[str, list[str]], max_lines: int = MAX_EXCERPT_LINES) -> Extraction:
    """logs: stage → its lines, in order (line 1 first). A stage that never ran → []."""
    parsed = {stage: parse(stage, logs.get(stage, [])) for stage in STAGES}
    counts = {stage: Counter(line.template for line in parsed[stage]) for stage in STAGES}
    facts = _facts(parsed, counts)
    excerpts = _select(parsed, counts, facts, max_lines)
    return Extraction(
        facts=facts,
        excerpts=excerpts,
        fingerprint=_fingerprint(parsed, counts, facts),
        total_lines=sum(len(lines) for lines in parsed.values()),
    )


def _is_rare(line: LogLine, counts: dict[str, Counter]) -> bool:
    return counts[line.stage][line.template] <= RARE


def _facts(parsed: dict[str, list[LogLine]], counts: dict[str, Counter]) -> Facts:
    stages, header, manifest, sessions = {}, {}, {}, []
    for stage, lines in parsed.items():
        checksum = failed = None
        for line in lines:
            if match := re.search(r"checksum=(sha256:\w+)", line.message):
                checksum = match.group(1)
            if line.level == "ERROR" and (
                match := re.search(r"failed error_code=(\S+)", line.message)
            ):
                failed = match.group(1)
            if stage != "UPLOAD":
                continue
            if line.message.startswith("disk header "):
                # sessions= differs from disk to disk: not part of the header's identity.
                header = dict(re.findall(r"(\w+)=(\S+)", line.message))
                header.pop("sessions", None)
            if match := re.match(r"MANIFEST sensor=(\w+) files=(\d+) bytes=(\d+)", line.message):
                sensor, files, size = match.groups()
                manifest[sensor] = SensorManifest(
                    files=int(files), bytes=int(size), line=line.line_no
                )
            if match := re.match(
                r"session=(\d+) started drive_start=(\S+) duration_s=(\d+)", line.message
            ):
                number, start, seconds = match.groups()
                sessions.append(
                    Session(
                        session=int(number),
                        drive_start=start,
                        seconds=int(seconds),
                        line=line.line_no,
                    )
                )

        stamped = [line for line in lines if line.ts is not None]
        per_second = [line for line in lines if line.second is not None]
        last = per_second[-1].second if per_second else None
        stages[stage] = StageFacts(
            ran=bool(lines),
            total_lines=len(lines),
            completed=bool(lines) and f"{stage.lower()} completed" in lines[-1].message,
            failed_error_code=failed,
            first_ts=stamped[0].text.split(" ", 1)[0] if stamped else None,
            last_ts=stamped[-1].text.split(" ", 1)[0] if stamped else None,
            checksum=checksum,
            seconds_logged=len(per_second),
            last_second=f"session={last[0]} t={last[1]}" if last else None,
            warn_count=sum(line.level == "WARN" for line in lines),
            error_count=sum(line.level == "ERROR" for line in lines),
            longest_gap=_longest_gap(stamped),
            routine_warnings=_routine_warnings(lines, counts[stage]),
        )

    lost = [r for stage in STAGES for r in _lost_ranges(stage, parsed[stage])]
    # The pipeline states the checksum it received as its input; compare all we have.
    known = [s.checksum for s in stages.values() if s.checksum]
    return Facts(
        stages=stages,
        device_header=header,
        sessions=sessions,
        manifest=manifest,
        empty_sensors=[sensor for sensor, m in manifest.items() if m.files == 0],
        checksums_match=len(set(known)) == 1 if len(known) >= 2 else None,
        unfinished_stages=[s for s, f in stages.items() if f.ran and not f.completed],
        lost=lost,
        cross_check=_cross_check(lost),
    )


def _lost_ranges(stage: str, lines: list[LogLine]) -> list[LostRange]:
    """Merge consecutive per-second lines that miss the same sensor for the same reason."""
    ranges: list[LostRange] = []
    open_: dict[tuple[str, str], LostRange] = {}
    previous_session = None
    for line in lines:
        second = line.second
        if second is None:
            continue
        session, clock = second
        lost = line.lost
        for key in list(open_):
            # A range ends when the sensor is back or a new session starts.
            if session != previous_session or lost.get(key[0]) != key[1]:
                del open_[key]
        for sensor, reason in lost.items():
            current = open_.get((sensor, reason))
            if current is None:
                current = LostRange(
                    stage=stage,
                    sensor=sensor,
                    reason=reason,
                    session=session,
                    from_t=clock,
                    to_t=clock,
                    seconds=0,
                    first_line=line.line_no,
                    last_line=line.line_no,
                )
                open_[(sensor, reason)] = current
                ranges.append(current)
            current.to_t, current.last_line = clock, line.line_no
            current.seconds += 1
        previous_session = session
    return ranges


def _overlaps(a: LostRange, b: LostRange) -> bool:
    return a.session == b.session and a.from_t <= b.to_t and b.from_t <= a.to_t


def _cross_check(lost: list[LostRange]) -> list[CrossCheck]:
    upload = [r for r in lost if r.stage == "UPLOAD"]
    checks = []
    for r in (r for r in lost if r.stage == "PIPELINE"):
        match = next(
            (u for u in upload if u.sensor == r.sensor and _overlaps(u, r)),
            None,
        )
        checks.append(
            CrossCheck(
                sensor=r.sensor,
                session=r.session,
                from_t=r.from_t,
                to_t=r.to_t,
                seconds=r.seconds,
                pipeline_reason=r.reason,
                lost_in="UPLOAD" if match else "PIPELINE",
                upload_reason=match.reason if match else None,
                upload_lines=[match.first_line, match.last_line] if match else [],
            )
        )
    return checks


def _longest_gap(stamped: list[LogLine]) -> Gap | None:
    best = None
    for before, after in zip(stamped, stamped[1:], strict=False):
        seconds = (after.ts - before.ts).total_seconds()
        if seconds >= GAP_SECONDS and (best is None or seconds > best.seconds):
            best = Gap(seconds=round(seconds, 1), line=after.line_no)
    return best


def _routine_warnings(lines: list[LogLine], counts: Counter) -> list[RoutineWarning]:
    """Repeated warnings; per-second lines are not here, they are in facts.lost."""
    groups: dict[str, list[int]] = {}
    for line in lines:
        if line.level == "WARN" and line.second is None and counts[line.template] > RARE:
            groups.setdefault(line.template, []).append(line.line_no)
    return [
        RoutineWarning(template=t, count=len(n), first_line=n[0], last_line=n[-1])
        for t, n in groups.items()
    ]


def _select(
    parsed: dict[str, list[LogLine]], counts: dict[str, Counter], facts: Facts, max_lines: int
) -> list[Excerpt]:
    """Pick lines by priority until the budget is used; return them in log order."""
    chosen: set[tuple[str, int]] = set()

    def add(stage: str, first: int, last: int) -> None:
        total = len(parsed[stage])
        for number in range(max(1, first), min(total, last) + 1):
            if len(chosen) >= max_lines:
                return
            chosen.add((stage, number))

    every = [line for stage in STAGES for line in parsed[stage]]
    # 1. Structure: header, sessions, manifest, checksums, completion or failure.
    for line in every:
        if STRUCTURAL.search(line.message):
            add(line.stage, line.line_no, line.line_no)
    # 2. Errors, with context.
    for line in every:
        if line.level == "ERROR":
            add(line.stage, line.line_no - CONTEXT, line.line_no + CONTEXT)
    # 3. Where a sensor goes missing and comes back, in both logs: the lines before a
    #    range usually say why. The seconds in between are in facts.lost.
    for r in facts.lost:
        add(r.stage, r.first_line - CONTEXT, r.first_line + 1)
        add(r.stage, r.last_line, r.last_line + 1)
    # 4. Rare warnings, with context. Routine ones are in facts.routine_warnings.
    for line in every:
        if line.level == "WARN" and line.second is None and _is_rare(line, counts):
            add(line.stage, line.line_no - CONTEXT, line.line_no + CONTEXT)
    # 5. The end of a stage that did not finish: where it stopped.
    for stage in facts.unfinished_stages:
        total = len(parsed[stage])
        add(stage, total - TAIL + 1, total)
    # 6. Around a long silence.
    for stage, stage_facts in facts.stages.items():
        if stage_facts.longest_gap:
            add(stage, stage_facts.longest_gap.line - 1, stage_facts.longest_gap.line)
    # 7. Other rare lines (unusual INFO, unparsable lines), alone.
    for line in every:
        if line.level in ("INFO", "?") and _is_rare(line, counts):
            add(line.stage, line.line_no, line.line_no)

    order = {stage: i for i, stage in enumerate(STAGES)}
    return [
        Excerpt(stage=stage, line=number, text=parsed[stage][number - 1].text)
        for stage, number in sorted(chosen, key=lambda key: (order[key[0]], key[1]))
    ]


def _fingerprint(
    parsed: dict[str, list[LogLine]], counts: dict[str, Counter], facts: Facts
) -> list[str]:
    tokens = set()
    for stage, stage_facts in facts.stages.items():
        if stage_facts.failed_error_code:
            tokens.add(f"failed:{stage}:{stage_facts.failed_error_code}")
        elif stage_facts.ran and not stage_facts.completed:
            tokens.add(f"stopped:{stage}")
        if stage_facts.longest_gap:
            tokens.add(f"gap:{stage}")
    tokens |= {f"empty_sensor:{sensor}" for sensor in facts.empty_sensors}
    # Where data was lost and why; "input_missing" only repeats an upload loss.
    tokens |= {f"lost:{r.stage}:{r.sensor}:{r.reason}" for r in facts.lost if r.reason != DERIVED}
    if facts.checksums_match is False:
        tokens.add("checksum_mismatch")
    tokens |= {f"{key}:{value}" for key, value in facts.device_header.items()}
    for stage in STAGES:
        for line in parsed[stage]:
            rare_problem = line.level in ("WARN", "ERROR") and _is_rare(line, counts)
            if rare_problem and line.second is None and not STRUCTURAL.search(line.message):
                tokens.add(f"{line.level}:{line.component}:{line.template}")
    return sorted(tokens)
