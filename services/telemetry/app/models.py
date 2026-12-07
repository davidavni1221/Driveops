"""Request and response bodies (Pydantic). Unknown fields are rejected (422)."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

# Plain IDs only: safe in URLs, logs and SQL parameters.
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,100}$")]


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: Id
    station_id: Id
    disk_id: Id


class Run(BaseModel):
    run_id: str
    station_id: str
    disk_id: str
    stage: Literal["COPY", "UPLOAD", "PIPELINE"] | None
    status: Literal["IN_PROGRESS", "FAILED", "READY"]
    last_seq: int
    bytes_done: int
    bytes_total: int | None
    last_progress_at: str | None
    last_report_at: str | None
    created_at: str
