"""Settings from environment variables (see .env.example). Tests pass their own."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    # In Docker this is /data/telemetry.db (a volume); locally a file in the current folder.
    db_path: str = "telemetry.db"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(db_path=os.getenv("TELEMETRY_DB_PATH", cls.db_path))
