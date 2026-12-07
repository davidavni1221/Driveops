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
    # Outbox publisher. No queue URL → the publisher doesn't run and alerts wait in
    # the outbox table (local runs without AWS).
    sqs_queue_url: str | None = None
    aws_region: str | None = None
    publish_seconds: float = 1
    # Stations (the simulator) must send "Authorization: Bearer <token>" on every POST.
    # Not set → every POST is refused (503): a forgotten setting must not mean "open".
    station_token: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            db_path=os.getenv("TELEMETRY_DB_PATH", cls.db_path),
            stall_seconds=float(os.getenv("STALL_SECONDS", cls.stall_seconds)),
            stall_check_seconds=float(os.getenv("STALL_CHECK_SECONDS", cls.stall_check_seconds)),
            sqs_queue_url=os.getenv("SQS_QUEUE_URL") or None,
            aws_region=os.getenv("AWS_REGION") or None,
            station_token=os.getenv("STATION_TOKEN") or None,
        )
