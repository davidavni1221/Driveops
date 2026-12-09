"""Request and response bodies (Pydantic). Unknown fields are rejected (422)."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CaseType = Literal["ALERT", "TICKET"]
Status = Literal["OPEN", "INVESTIGATING", "ASSIGNED", "RESOLVED"]
# Who can own a case. The AI suggests one of these; the operator decides (spec §3).
Team = Literal["Vehicle", "Station Support", "Infrastructure", "Data Engineering"]
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,100}$")]


class TicketCreate(BaseModel):
    """A request from a data team, in plain words (spec §1)."""

    model_config = ConfigDict(extra="forbid")

    requester_team: str = Field(pattern=r"^[A-Za-z0-9 _-]{1,40}$")
    disk_id: Id
    description: str = Field(min_length=1, max_length=2000)


class CasePatch(BaseModel):
    """One operator action. Send what changes: a new status, an owner, a note, or a mix."""

    model_config = ConfigDict(extra="forbid")

    status: Status | None = None
    owner_team: Team | None = None
    note: str | None = Field(default=None, min_length=1, max_length=2000)

    @model_validator(mode="after")
    def something_to_do(self) -> "CasePatch":
        if self.status is None and self.owner_team is None and self.note is None:
            raise ValueError("send at least one of status, owner_team, note")
        return self


class RememberIn(BaseModel):
    """What the operator learned, for the incident memory (sent after resolving)."""

    model_config = ConfigDict(extra="forbid")

    failed_stage: Literal["VEHICLE", "COPY", "UPLOAD", "PIPELINE", "UNKNOWN"]
    cause: str = Field(min_length=5, max_length=1000)
    fix: str = Field(min_length=5, max_length=1000)
    # Defaults to the case's owner team (set when it was assigned).
    owner_team: Team | None = None


class CaseAction(BaseModel):
    action_id: int
    type: str
    user: str
    from_status: Status | None
    to_status: Status | None
    owner_team: str | None
    note: str
    at: str


class Case(BaseModel):
    case_id: int
    type: CaseType
    status: Status
    disk_id: str
    run_id: str | None
    station_id: str | None
    stage: str | None
    error_code: str | None
    requester_team: str | None
    description: str
    owner_team: str | None
    details: dict
    opened_at: str
    updated_at: str


class CaseDetail(Case):
    actions: list[CaseAction]


class CaseView(CaseDetail):
    """The case page: the case, its history, and the run as Telemetry sees it now."""

    # ok · no_run (ticket not linked yet) · not_found · unavailable (Telemetry down)
    run_data: Literal["ok", "no_run", "not_found", "unavailable"]
    run_context: dict | None  # Telemetry's GET /runs/{id}/context, when run_data is ok


class AlertMessage(BaseModel):
    """What Telemetry's outbox publishes to SQS (services/telemetry/app/events.py)."""

    message_id: str = Field(min_length=1, max_length=200)
    type: Literal["ALERT"]
    alert_code: Id
    run_id: Id
    station_id: Id
    disk_id: Id
    stage: Literal["COPY", "UPLOAD", "PIPELINE"]
    message: str = Field(default="", max_length=2000)
    detected_at: str
    details: dict = {}
