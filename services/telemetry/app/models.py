"""Request and response bodies (Pydantic). Unknown fields are rejected (422)."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

# Plain IDs only: safe in URLs, logs and SQL parameters.
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,100}$")]
Stage = Literal["COPY", "UPLOAD", "PIPELINE"]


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
