"""Step 1 of an investigation: turn ~9,000 noisy log lines into something to reason about.

Pure code, no AI. Three outputs:
- facts: what code can measure for sure (manifest per sensor, checksums per stage,
  completed or not, time gaps, repeated routine warnings).
- excerpts: the ~200 lines worth reading, each with its stage and line number, so the
  AI can cite them and the validator can check every citation.
- fingerprint: a short set of tokens describing the fault (error codes, empty sensors,
  rare warning templates). The same fault on another disk or station gives the same
  fingerprint, so past cases can be matched exactly, not only by similar wording.

Logs are untrusted input: a line that doesn't match the format is kept as plain text,
never dropped and never executed.
"""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel

STAGES = ("COPY", "UPLOAD", "PIPELINE")
MAX_EXCERPT_LINES = 200
CONTEXT = 3  # lines before and after a WARN/ERROR line
TAIL = 20  # last lines of a stage that did not finish
RARE = 3  # a message template seen at most this often in a stage is "rare"
GAP_SECONDS = 5.0  # normal lines are < 1 s apart; a longer silence is a fact

LINE = re.compile(r"^(\S+) (DEBUG|INFO|WARN|ERROR) \[([\w-]+)\] (.*)$")
# Lines that make up the run's structure. Always kept: they are the facts' evidence.
STRUCTURAL = re.compile(
    r"\b(started station=|device header |input verified |MANIFEST |checksum=|completed\b|"
    r"failed error_code=)"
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


def template(message: str) -> str:
    """The message with its changing parts removed: "chunk=12/90" → "chunk=#/#".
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
    """A WARN that repeats through the log (e.g. temperature): summarized, not excerpted."""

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
    warn_count: int
    error_count: int
    longest_gap: Gap | None
    routine_warnings: list[RoutineWarning]


class SensorManifest(BaseModel):
    files: int
    bytes: int
    line: int


class Facts(BaseModel):
    stages: dict[str, StageFacts]
    device_header: dict[str, str]
    manifest: dict[str, SensorManifest]
    empty_sensors: list[str]
    checksums_match: bool | None  # None: fewer than two checksums to compare
    unfinished_stages: list[str]  # ran but has no completion line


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
    stages, header, manifest = {}, {}, {}
    for stage, lines in parsed.items():
        checksum = failed = None
        for line in lines:
            if match := re.search(r"checksum=(sha256:\w+)", line.message):
                checksum = match.group(1)
            if line.level == "ERROR" and (
                match := re.search(r"failed error_code=(\S+)", line.message)
            ):
                failed = match.group(1)
            if stage == "COPY" and line.message.startswith("device header "):
                header = dict(re.findall(r"(\w+)=(\S+)", line.message))
            if stage == "COPY" and (
                match := re.match(r"MANIFEST sensor=(\w+) files=(\d+) bytes=(\d+)", line.message)
            ):
                sensor, files, size = match.groups()
                manifest[sensor] = SensorManifest(
                    files=int(files), bytes=int(size), line=line.line_no
                )

        stamped = [line for line in lines if line.ts is not None]
        stages[stage] = StageFacts(
            ran=bool(lines),
            total_lines=len(lines),
            completed=bool(lines) and f"{stage.lower()} completed" in lines[-1].message,
            failed_error_code=failed,
            first_ts=stamped[0].text.split(" ", 1)[0] if stamped else None,
            last_ts=stamped[-1].text.split(" ", 1)[0] if stamped else None,
            checksum=checksum,
            warn_count=sum(line.level == "WARN" for line in lines),
            error_count=sum(line.level == "ERROR" for line in lines),
            longest_gap=_longest_gap(stamped),
            routine_warnings=_routine_warnings(lines, counts[stage]),
        )

    # The pipeline states the checksum it received as its input; compare all we have.
    known = [s.checksum for s in stages.values() if s.checksum]
    return Facts(
        stages=stages,
        device_header=header,
        manifest=manifest,
        empty_sensors=[sensor for sensor, m in manifest.items() if m.files == 0],
        checksums_match=len(set(known)) == 1 if len(known) >= 2 else None,
        unfinished_stages=[s for s, f in stages.items() if f.ran and not f.completed],
    )


def _longest_gap(stamped: list[LogLine]) -> Gap | None:
    best = None
    for before, after in zip(stamped, stamped[1:], strict=False):
        seconds = (after.ts - before.ts).total_seconds()
        if seconds >= GAP_SECONDS and (best is None or seconds > best.seconds):
            best = Gap(seconds=round(seconds, 1), line=after.line_no)
    return best


def _routine_warnings(lines: list[LogLine], counts: Counter) -> list[RoutineWarning]:
    groups: dict[str, list[int]] = {}
    for line in lines:
        if line.level == "WARN" and counts[line.template] > RARE:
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
    # 1. Structure: header, manifest, checksums, completion or failure. Short and decisive.
    for line in every:
        if STRUCTURAL.search(line.message):
            add(line.stage, line.line_no, line.line_no)
    # 2. Errors, with context.
    for line in every:
        if line.level == "ERROR":
            add(line.stage, line.line_no - CONTEXT, line.line_no + CONTEXT)
    # 3. Rare warnings, with context. Routine ones are in facts.routine_warnings.
    for line in every:
        if line.level == "WARN" and _is_rare(line, counts):
            add(line.stage, line.line_no - CONTEXT, line.line_no + CONTEXT)
    # 4. The end of a stage that did not finish: where it stopped.
    for stage in facts.unfinished_stages:
        total = len(parsed[stage])
        add(stage, total - TAIL + 1, total)
    # 5. Around a long silence.
    for stage, stage_facts in facts.stages.items():
        if stage_facts.longest_gap:
            add(stage, stage_facts.longest_gap.line - 1, stage_facts.longest_gap.line)
    # 6. Other rare lines (unusual INFO, unparsable lines), alone.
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
    if facts.checksums_match is False:
        tokens.add("checksum_mismatch")
    tokens |= {f"{key}:{value}" for key, value in facts.device_header.items()}
    for stage in STAGES:
        for line in parsed[stage]:
            rare_problem = line.level in ("WARN", "ERROR") and _is_rare(line, counts)
            if rare_problem and not STRUCTURAL.search(line.message):
                tokens.add(f"{line.level}:{line.component}:{line.template}")
    return sorted(tokens)
