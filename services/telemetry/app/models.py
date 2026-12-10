"""Request and response bodies (Pydantic). Unknown fields are rejected (422)."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

# Plain IDs only: safe in URLs, logs and SQL parameters.
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,100}$")]
# The station uploads the disk (the copy is part of it); the cloud pipeline processes it.
Stage = Literal["UPLOAD", "PIPELINE"]
STAGES: tuple[Stage, ...] = ("UPLOAD", "PIPELINE")


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: Id
    station_id: Id
    disk_id: Id


class Run(BaseModel):
    run_id: str
    station_id: str
    disk_id: str
    stage: Stage | None
    status: Literal["IN_PROGRESS", "FAILED", "READY"]
    last_seq: int
    bytes_done: int
    bytes_total: int | None
    last_progress_at: str | None
    last_report_at: str | None
    created_at: str


class Progress(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bytes_done: int = Field(ge=0)
    bytes_total: int = Field(ge=0)

    @model_validator(mode="after")
    def done_not_above_total(self) -> "Progress":
        if self.bytes_done > self.bytes_total:
            raise ValueError("bytes_done is greater than bytes_total")
        return self


class EventIn(BaseModel):
    """What a station sends (CLAUDE.md "Event"); same shape the simulator generates."""

    model_config = ConfigDict(extra="forbid")

    event_id: Id
    run_id: Id
    station_id: Id
    seq: int = Field(ge=1)
    stage: Stage
    status: Literal["STARTED", "IN_PROGRESS", "COMPLETED", "FAILED"]
    progress: Progress
    error_code: Id | None = None
    message: str = Field(default="", max_length=2000)
    ts: AwareDatetime  # must include a time zone, e.g. "...Z"

    @model_validator(mode="after")
    def error_code_only_when_failed(self) -> "EventIn":
        if (self.status == "FAILED") != (self.error_code is not None):
            raise ValueError("error_code is required for FAILED, and only for it")
        return self


class EventResult(BaseModel):
    event_id: str
    duplicate: bool  # this exact event was already stored
    applied: bool  # the event changed the run's current state
    run: Run


# --- logs --------------------------------------------------------------------

MAX_BATCH = 1000  # lines per POST; the simulator sends a 3,000-line log in 3 batches
MAX_PAGE = 2000  # lines per GET
LEVELS = ("DEBUG", "INFO", "WARN", "ERROR")


class LogBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: Stage
    first_line: int = Field(ge=1, description="Line number of lines[0], 1-based")
    lines: list[Annotated[str, Field(max_length=4000)]] = Field(min_length=1, max_length=MAX_BATCH)


class LogBatchResult(BaseModel):
    stage: Stage
    first_line: int
    received: int
    stored: int  # new lines; 0 means the whole batch was already there
    duplicate: bool
    total_lines: int  # lines of this stage stored so far


class LogLine(BaseModel):
    line_no: int
    ts: str
    level: str
    component: str
    text: str  # the full original line


class LogPage(BaseModel):
    run_id: str
    stage: Stage
    total_lines: int
    from_line: int
    to_line: int  # last line actually returned (0 if none)
    lines: list[LogLine]
    # Only when searching (level= or q=); the lines are then the matches, not a range.
    matched_total: int | None = None  # matches in the whole stage log
    matched_before: int | None = None  # matches before 'from' (to show "matches 201-400 of N")
    next_from: int | None = None  # where the next page of matches starts; None = no more


# --- context -----------------------------------------------------------------


class StoredEvent(BaseModel):
    event_id: str
    seq: int
    stage: Stage
    status: str
    bytes_done: int
    bytes_total: int
    error_code: str | None
    message: str
    ts: str  # station time
    received_at: str  # server time


class StageLogInfo(BaseModel):
    total_lines: int
    last_ts: str | None


class RunContext(BaseModel):
    """Everything about one run except the log lines themselves (those are paged)."""

    run: Run
    events: list[StoredEvent]  # ordered by seq
    logs: dict[Stage, StageLogInfo]
