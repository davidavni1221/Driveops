"""Settings from environment variables (see .env.example). Tests pass their own."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    telemetry_url: str = "http://localhost:8001"
    cases_url: str = "http://localhost:8000"
    # Sent as "Authorization: Bearer <token>", like a real station would.
    station_token: str = ""
    # Pause between events, so the UI can watch a run progress. 0 in tests.
    event_seconds: float = 0.3

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            telemetry_url=os.getenv("TELEMETRY_URL", cls.telemetry_url),
            cases_url=os.getenv("CASES_URL", cls.cases_url),
            station_token=os.getenv("STATION_TOKEN", ""),
            event_seconds=float(os.getenv("SIM_EVENT_SECONDS", cls.event_seconds)),
        )
