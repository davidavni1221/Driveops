"""Request and response bodies (Pydantic). Unknown fields are rejected (422)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CaseType = Literal["ALERT", "TICKET"]
Status = Literal["OPEN", "INVESTIGATING", "ASSIGNED", "RESOLVED"]
# Who can own a case. The AI suggests one of these; the operator decides (spec §3).
Team = Literal["Vehicle", "Station Support", "Infrastructure", "Data Engineering"]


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
