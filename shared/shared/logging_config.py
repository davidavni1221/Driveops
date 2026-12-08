"""Structured logs: one JSON object per line, with request_id (spec §8).

Call configure_logging("telemetry") once when a service starts. After that, a normal
    logger.info("run created", extra={"run_id": "r-42"})
prints:
    {"ts": "...", "level": "INFO", "service": "telemetry", "logger": "...",
     "message": "run created", "request_id": "...", "run_id": "r-42"}
"""

import json
import logging
import os
import sys
from datetime import UTC, datetime
from typing import TextIO

from shared.request_id import current_request_id

# Attributes every LogRecord has. Anything else came from extra={...}.
# color_message: uvicorn's copy of the message with terminal colors; noise in JSON.
_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message",
    "asctime",
    "color_message",
}


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str):
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self.service,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": current_request_id(),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD and key not in entry:
                entry[key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        # default=str: a value json can't handle (e.g. datetime) is written as text.
        return json.dumps(entry, default=str)


def configure_logging(service: str, level: str | None = None, stream: TextIO | None = None) -> None:
    """Send all logs (ours and uvicorn's) to one JSON handler. Safe to call twice."""
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter(service))

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel((level or os.getenv("LOG_LEVEL", "INFO")).upper())

    # uvicorn installs its own text handlers; route its logs through ours instead.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = []
        uvicorn_logger.propagate = True

    # httpx logs every outgoing request at INFO. The receiving service already logs each
    # request (with the same X-Request-ID), so these lines are only noise. Errors still show.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
