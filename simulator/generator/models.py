"""The shape of a scenario file (simulator/scenarios/*.yaml).

Pydantic checks every file on load, so a typo in a YAML fails fast with a clear
message instead of producing a wrong log.
"""

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Stage = Literal["COPY", "UPLOAD", "PIPELINE"]
STAGES: tuple[Stage, ...] = ("COPY", "UPLOAD", "PIPELINE")

SENSORS = ("front_cam", "rear_cam", "left_cam", "right_cam", "radar", "gps", "can")

# Who can own a case; same list as the Cases service (spec §3).
Team = Literal["Vehicle", "Station Support", "Infrastructure", "Data Engineering"]

# An injected line without its timestamp: "ERROR [copy] device removed".
RAW_LINE = re.compile(r"^(DEBUG|INFO|WARN|ERROR) \[[a-z_]+\] \S.*$")


class Strict(BaseModel):
    # Unknown keys are errors, so "outcom: failed" is caught.
    model_config = ConfigDict(extra="forbid")


class Injection(Strict):
    at: float = Field(ge=0, le=1, description="Position in the log, 0 = start, 1 = end")
    lines: list[str] = Field(min_length=1)
    # Real time between these lines, e.g. 30 for retries after a 30 s timeout.
    # Without it, lines are 50-400 ms apart.
    seconds_between: float | None = Field(default=None, gt=0)

    @field_validator("lines")
    @classmethod
    def lines_have_log_format(cls, lines: list[str]) -> list[str]:
        for line in lines:
            if not RAW_LINE.match(line):
                raise ValueError(f"not '<LEVEL> [<component>] <message>': {line!r}")
        return lines


class SensorFiles(Strict):
    files: int = Field(ge=0)
    bytes: int = Field(ge=0)


class StagePlan(Strict):
    # completed: ends with "... completed" · failed: ends with an ERROR and error_code
    # stalled: the log just stops (no completion line, no error)
    outcome: Literal["completed", "failed", "stalled"] = "completed"
    error_code: str | None = None
    inject: list[Injection] = []
    # COPY only: override the manifest of some sensors, e.g. rear_cam files=0.
    manifest: dict[str, SensorFiles] = {}
    # COPY only: override header fields, e.g. firmware.
    header: dict[str, str] = {}
    # UPLOAD only: the uploaded checksum differs from the copied one.
    checksum_mismatch: bool = False

    @model_validator(mode="after")
    def error_code_only_when_failed(self) -> "StagePlan":
        if (self.outcome == "failed") != (self.error_code is not None):
            raise ValueError("error_code is required for outcome=failed, and only for it")
        if self.outcome == "stalled" and not any(i.seconds_between for i in self.inject):
            raise ValueError("a stalled stage needs an injection with seconds_between")
        unknown = set(self.manifest) - set(SENSORS)
        if unknown:
            raise ValueError(f"unknown sensors: {sorted(unknown)}")
        return self


class Ticket(Strict):
    team: str
    text: str


class Expected(Strict):
    """The right answer. Tests check it against the logs; the AI eval (milestone 7) uses it."""

    failed_stage: Literal["VEHICLE", "COPY", "UPLOAD", "PIPELINE", "UNKNOWN"]
    evidence: list[str] = Field(min_length=1, description="Text that must appear in the logs")
    ruled_out: list[Stage] = []
    owner_team: Team
    cause: str = Field(min_length=10, description="The root cause, in one sentence")
    fix: str = Field(min_length=10, description="What resolved it")


class History(Strict):
    """Past resolved cases of this fault, for the incident memory (milestone 5).

    A scenario without history is a fault the memory has never seen: the AI must say
    "new problem" instead of pretending it happened before.
    """

    count: int = Field(ge=1, le=20)
    # TICKET or ALERT. Defaults to the scenario's type; required for type=eval.
    case_type: Literal["TICKET", "ALERT"] | None = None
    # How the past cases were reported. "{disk}" becomes the disk id.
    reports: list[str] = Field(min_length=1)
    # What the operator wrote when resolving; picked in turn, so wording varies.
    fixes: list[str] = Field(min_length=1)
    requester_teams: list[str] = []


class Scenario(Strict):
    name: str = Field(pattern=r"^[a-z0-9_]+$")
    type: Literal["healthy", "ticket", "alert", "eval"]
    description: str
    disk_id: str = "D-1000"
    ticket: Ticket | None = None
    alert_code: str | None = None
    stages: dict[Stage, StagePlan] = {}
    expected: Expected | None = None
    history: History | None = None

    @model_validator(mode="after")
    def check_consistency(self) -> "Scenario":
        if (self.type == "ticket") != (self.ticket is not None):
            raise ValueError("ticket is required for type=ticket, and only for it")
        if (self.type == "alert") != (self.alert_code is not None):
            raise ValueError("alert_code is required for type=alert, and only for it")
        if (self.type == "healthy") == (self.expected is not None):
            raise ValueError("expected is required, except for type=healthy")
        if self.history and self.type == "eval" and self.history.case_type is None:
            raise ValueError("history.case_type is required for type=eval")
        if self.history and self.type == "healthy":
            raise ValueError("a healthy scenario has no history")

        # A stage after a failed/stalled one never runs, so it must not be described.
        stopped_at = None
        for stage in STAGES:
            if stopped_at and stage in self.stages:
                raise ValueError(f"{stage} is listed but {stopped_at} did not complete")
            if self.plan(stage).outcome != "completed":
                stopped_at = stage

        for stage, plan in self.stages.items():
            if self.type == "alert" and plan.error_code not in (None, self.alert_code):
                raise ValueError(f"{stage}.error_code must equal alert_code {self.alert_code}")
            if stage != "COPY" and (plan.manifest or plan.header):
                raise ValueError("manifest and header are COPY-only")
            if stage != "UPLOAD" and plan.checksum_mismatch:
                raise ValueError("checksum_mismatch is UPLOAD-only")
        return self

    @property
    def history_case_type(self) -> str | None:
        if self.history is None:
            return None
        return self.history.case_type or self.type.upper()

    def plan(self, stage: Stage) -> StagePlan:
        """The plan for a stage; a stage not listed completes normally."""
        return self.stages.get(stage, StagePlan())


def load_scenario(path: Path) -> Scenario:
    scenario = Scenario.model_validate(yaml.safe_load(path.read_text()))
    if scenario.name != path.stem:
        raise ValueError(f"{path.name}: name must match the file name, got {scenario.name!r}")
    return scenario


SCENARIOS_DIR = Path(__file__).resolve().parent.parent / "scenarios"


def load_all(directory: Path = SCENARIOS_DIR) -> dict[str, Scenario]:
    return {p.stem: load_scenario(p) for p in sorted(directory.glob("*.yaml"))}
