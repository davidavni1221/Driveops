"""Settings from environment variables (see .env.example). Tests pass their own."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    # In Docker this is /data/telemetry.db (a volume); locally a file in the current folder.
    db_path: str = "telemetry.db"
    # UPLOAD_NO_PROGRESS: seconds without bytes_done growing during an active UPLOAD.
    stall_seconds: float = 60
    # How often the detector looks. With 60 + 5, a stall is caught within 65 s (spec: 70).
    stall_check_seconds: float = 5
    # Background workers (detector, later the publisher). Tests turn them off and call
    # the check functions directly with a fake clock.
    run_workers: bool = True

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            db_path=os.getenv("TELEMETRY_DB_PATH", cls.db_path),
            stall_seconds=float(os.getenv("STALL_SECONDS", cls.stall_seconds)),
            stall_check_seconds=float(os.getenv("STALL_CHECK_SECONDS", cls.stall_check_seconds)),
        )
