"""The events a station sends to Telemetry for one stage (spec §4, CLAUDE.md "Event").

Derived from the same lines as the log, so the two always agree: every event's
ts is the ts of a log line, and bytes_done follows the stage's progress.

Per stage (UPLOAD, then PIPELINE):
STARTED → IN_PROGRESS every ~10% of the log → COMPLETED or FAILED.
A stalled stage has no final event; instead the station keeps reporting
IN_PROGRESS with the same bytes_done while it retries. That is what the stall
detector must notice: reports keep coming, progress doesn't.
"""

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from generator.models import Stage, StagePlan

if TYPE_CHECKING:  # only for type hints; avoids a circular import with build.py
    from generator.build import GeneratedRun, Line

Status = Literal["STARTED", "IN_PROGRESS", "COMPLETED", "FAILED"]
REPORTS_PER_STAGE = 10


class Progress(BaseModel):
    bytes_done: int
    bytes_total: int


class Event(BaseModel):
    event_id: str
    run_id: str
    station_id: str
    seq: int
    stage: Stage
    status: Status
    progress: Progress
    error_code: str | None = None
    message: str = ""
    ts: str


def stage_events(
    run: "GeneratedRun", stage: Stage, plan: StagePlan, lines: list["Line"], first_seq: int
) -> list[Event]:
    total = run.bytes_total
    events: list[Event] = []

    def add(status: Status, line: "Line", **extra) -> None:
        seq = first_seq + len(events)
        events.append(
            Event(
                event_id=f"{run.run_id}-{seq:04d}",
                run_id=run.run_id,
                station_id=run.station_id,
                seq=seq,
                stage=stage,
                status=status,
                progress=Progress(bytes_done=int(line.done * total), bytes_total=total),
                ts=line.ts,
                **extra,
            )
        )

    # (line index, status, extra fields); sorted at the end so seq follows time.
    planned: list[tuple[int, Status, dict]] = [(0, "STARTED", {})]
    step = max(len(lines) // REPORTS_PER_STAGE, 1)
    planned += [(i, "IN_PROGRESS", {}) for i in range(step, len(lines) - 1, step)]

    last = len(lines) - 1
    if plan.outcome == "completed":
        planned.append((last, "COMPLETED", {}))
    elif plan.outcome == "failed":
        # The message is the line before "<stage> failed": the real reason.
        reason = _message(lines[-2]) if len(lines) > 1 else ""
        planned.append((last, "FAILED", {"error_code": plan.error_code, "message": reason}))
    else:
        # Stalled: the station is alive and retrying. Each slow retry line is reported
        # as IN_PROGRESS with the same bytes_done. No final event.
        planned += [
            (i, "IN_PROGRESS", {"message": _message(line)})
            for i, line in enumerate(lines)
            if line.pause_s is not None
        ]

    # Same line twice (a periodic report on a retry line): keep the one with a message.
    seen = set()
    for index, status, extra in sorted(planned, key=lambda p: (p[0], not p[2])):
        if (index, status) not in seen:
            seen.add((index, status))
            add(status, lines[index], **extra)

    return events


def _message(line: "Line") -> str:
    """'WARN [upload] request timeout ms=30000' → 'request timeout ms=30000'."""
    return line.text.split("] ", 1)[1]
