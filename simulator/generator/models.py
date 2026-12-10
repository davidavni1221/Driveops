"""The shape of a scenario file (simulator/scenarios/*.yaml).

Pydantic checks every file on load, so a typo in a YAML fails fast with a clear
message instead of producing a wrong log.

The model (spec §2): a disk holds 1-3 sessions (drives). The station uploads it
(UPLOAD), then the cloud processes it (PIPELINE). Both logs have one line per second
of driving, keyed by session and drive time (t=), so the two can be compared second
by second.
"""

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Stage = Literal["UPLOAD", "PIPELINE"]
STAGES: tuple[Stage, ...] = ("UPLOAD", "PIPELINE")

SENSORS = ("front_cam", "rear_cam", "left_cam", "right_cam", "radar", "gps", "can")
Sensor = Literal["front_cam", "rear_cam", "left_cam", "right_cam", "radar", "gps", "can"]

MAX_SESSIONS = 3

# Who can own a case; same list as the Cases service (spec §3).
Team = Literal["Vehicle", "Station Support", "Infrastructure", "Data Engineering"]

# An injected line without its timestamp: "ERROR [upload] device removed".
RAW_LINE = re.compile(r"^(DEBUG|INFO|WARN|ERROR) \[[a-z_]+\] \S.*$")


class Strict(BaseModel):
    # Unknown keys are errors, so "outcom: failed" is caught.
    model_config = ConfigDict(extra="forbid")


class Injection(Strict):
    """Lines that tell the story of the fault, placed at a moment of the drive."""

    session: int = Field(default=1, ge=1, le=MAX_SESSIONS)
    at: float = Field(ge=0, le=1, description="Position in the session, 0 = start, 1 = end")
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


class Gap(Strict):
    """Seconds of one sensor that are lost in this stage.

    Lost in UPLOAD: the upload log says missing=<sensor>:<reason>, and the pipeline,
    which only gets what was uploaded, says empty=<sensor>:input_missing.
    Lost in PIPELINE: the upload log is clean; the pipeline says empty=<sensor>:<reason>.
    """

    sensor: Sensor
    session: int | None = Field(default=None, ge=1, le=MAX_SESSIONS, description="None: all")
    at: float = Field(default=0, ge=0, le=1, description="Where in the session it starts")
    seconds: int | None = Field(default=None, ge=1, description="None: to the session's end")
    reason: str = Field(pattern=r"^[a-z_]+$")


class StagePlan(Strict):
    # completed: ends with "... completed" · failed: ends with an ERROR and error_code
    # stalled: the log just stops (no completion line, no error)
    # A failed or stalled stage stops right after its last injection.
    outcome: Literal["completed", "failed", "stalled"] = "completed"
    error_code: str | None = None
    inject: list[Injection] = []
    gaps: list[Gap] = []
    # UPLOAD only: override fields of the disk header, e.g. firmware.
    header: dict[str, str] = {}
    # UPLOAD only: the data the pipeline received differs from what the station sent.
    checksum_mismatch: bool = False
    # The stage runs this many times slower than usual (e.g. 20 on a backup link):
    # the time between its lines grows, so the log really shows the slowness.
    slow_factor: float = Field(default=1, ge=1, le=100)

    @model_validator(mode="after")
    def error_code_only_when_failed(self) -> "StagePlan":
        if (self.outcome == "failed") != (self.error_code is not None):
            raise ValueError("error_code is required for outcome=failed, and only for it")
        if self.outcome != "completed" and not self.inject:
            raise ValueError("a failed or stalled stage needs an injection: where it stops")
        if self.outcome == "stalled" and not any(i.seconds_between for i in self.inject):
            raise ValueError("a stalled stage needs an injection with seconds_between")
        return self

    def stop(self) -> Injection | None:
        """The injection a failed/stalled stage stops at; None if it completes."""
        if self.outcome == "completed":
            return None
        return max(self.inject, key=lambda i: (i.session, i.at))


class Ticket(Strict):
    team: str
    # "{session}" and "{time}" become the session and drive time (HH:MM) of the
    # scenario's first gap, so the ticket points where a person would see the problem.
    text: str


class Expected(Strict):
    """The right answer. Tests check it against the logs; the AI eval (milestone 7) uses it."""

    failed_stage: Literal["VEHICLE", "UPLOAD", "PIPELINE", "UNKNOWN"]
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
    # How many drives are on the disk. None: random, 1-3 (at least as many as used).
    sessions: int | None = Field(default=None, ge=1, le=MAX_SESSIONS)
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
        if self.plan("UPLOAD").outcome != "completed" and "PIPELINE" in self.stages:
            raise ValueError("PIPELINE is listed but UPLOAD did not complete")

        if self.sessions is not None and self.sessions_used() > self.sessions:
            raise ValueError(f"a session above sessions={self.sessions} is used")

        for stage, plan in self.stages.items():
            if self.type == "alert" and plan.error_code not in (None, self.alert_code):
                raise ValueError(f"{stage}.error_code must equal alert_code {self.alert_code}")
            if stage != "UPLOAD" and (plan.header or plan.checksum_mismatch):
                raise ValueError("header and checksum_mismatch are UPLOAD-only")
        return self

    def sessions_used(self) -> int:
        """The highest session any injection or gap points at."""
        numbers = [1]
        for plan in self.stages.values():
            numbers += [i.session for i in plan.inject]
            numbers += [g.session for g in plan.gaps if g.session is not None]
        return max(numbers)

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
