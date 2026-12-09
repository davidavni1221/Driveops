"""Settings from environment variables (see .env.example). Tests pass their own."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    # In Docker this is /data/cases.db (a volume); locally a file in the current folder.
    db_path: str = "cases.db"
    # Background workers (the SQS consumer). Tests turn them off.
    run_workers: bool = True
    # Telemetry's internal address. In docker-compose: http://telemetry:8000.
    telemetry_url: str = "http://localhost:8001"
    # SQS consumer. No queue URL → the consumer doesn't run (local runs without AWS).
    sqs_queue_url: str | None = None
    aws_region: str | None = None
    # Long polling: SQS holds the request open up to this long waiting for a message.
    sqs_wait_seconds: int = 10
    # Demo login (spec §8). "name:password,name2:password2". Empty → nobody can log in.
    demo_users: str = ""
    # Signs the login cookie. Long and random; never in Git.
    session_secret: str = ""
    # Lets the simulator open tickets (POST /cases) without a login.
    station_token: str = ""
    # Send the cookie only over HTTPS. True on EC2 behind HTTPS.
    cookie_secure: bool = False
    simulator_url: str = "http://localhost:8003"
    # The Analyzer (AI investigations, incident memory). In docker-compose: http://analyzer:8000.
    analyzer_url: str = "http://localhost:8002"
    # Spec §5: wait up to 50 s: two model attempts of up to 20 s each, plus fetch and memory.
    analyzer_timeout_seconds: float = 50

    @property
    def users(self) -> dict[str, str]:
        pairs = (item.split(":", 1) for item in self.demo_users.split(",") if ":" in item)
        return {name.strip(): password for name, password in pairs if name.strip()}

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            db_path=os.getenv("CASES_DB_PATH", cls.db_path),
            telemetry_url=os.getenv("TELEMETRY_URL", cls.telemetry_url),
            sqs_queue_url=os.getenv("SQS_QUEUE_URL") or None,
            aws_region=os.getenv("AWS_REGION") or None,
            demo_users=os.getenv("DEMO_USERS", ""),
            session_secret=os.getenv("SESSION_SECRET", ""),
            station_token=os.getenv("STATION_TOKEN", ""),
            cookie_secure=os.getenv("COOKIE_SECURE", "").lower() in ("1", "true", "yes"),
            simulator_url=os.getenv("SIMULATOR_URL", cls.simulator_url),
            analyzer_url=os.getenv("ANALYZER_URL", cls.analyzer_url),
            analyzer_timeout_seconds=float(
                os.getenv("ANALYZER_TIMEOUT_SECONDS", cls.analyzer_timeout_seconds)
            ),
        )
