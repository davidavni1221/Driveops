"""Sends one generated run through the same APIs a real station and team would use.

Order, per stage: the stage's events (paced, so the UI shows progress), then the
stage's log in batches of 1,000 lines. A ticket scenario then opens a ticket in Cases.

Every call to Telemetry is idempotent (events by event_id, logs by line number), so a
failed call is simply retried: sending something twice can't create duplicates.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from generator.build import GeneratedRun
from generator.models import STAGES, Scenario
from shared.request_id import outgoing_headers

logger = logging.getLogger(__name__)

LOG_BATCH = 1000
ATTEMPTS = 3


@dataclass
class Simulation:
    """What the simulator panel shows about one run."""

    run_id: str
    scenario: str
    disk_id: str
    station_id: str
    events_total: int
    state: str = "running"  # running · done · failed
    events_sent: int = 0
    lines_sent: int = 0
    ticket_case_id: int | None = None
    error: str | None = None
    last_event: dict | None = field(default=None, repr=False)


class Sender:
    def __init__(
        self,
        telemetry: httpx.Client,
        cases: httpx.Client,
        token: str,
        event_seconds: float,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.telemetry = telemetry
        self.cases = cases
        self.auth = {"Authorization": f"Bearer {token}"}
        self.event_seconds = event_seconds
        self.sleep = sleep

    def post(self, http: httpx.Client, path: str, body: dict) -> httpx.Response:
        """POST with retries on network errors and 5xx. 4xx is our mistake: no retry."""
        for attempt in range(1, ATTEMPTS + 1):
            try:
                response = http.post(path, json=body, headers=self.auth | outgoing_headers())
            except httpx.HTTPError as exc:
                if attempt == ATTEMPTS:
                    raise RuntimeError(f"POST {path}: {type(exc).__name__}") from exc
            else:
                if response.status_code < 500:
                    if response.status_code >= 400:
                        raise RuntimeError(f"POST {path}: {response.status_code} {response.text}")
                    return response
                if attempt == ATTEMPTS:
                    raise RuntimeError(f"POST {path}: {response.status_code}")
            self.sleep(0.5 * attempt)  # back off a little before the next try
        raise AssertionError("unreachable")

    def run(self, run: GeneratedRun, scenario: Scenario, sim: Simulation) -> None:
        try:
            self._send(run, scenario, sim)
            sim.state = "done"
        except Exception as exc:
            sim.state, sim.error = "failed", str(exc)[:500]
            logger.exception("simulation failed", extra={"run_id": run.run_id})

    def _send(self, run: GeneratedRun, scenario: Scenario, sim: Simulation) -> None:
        self.post(
            self.telemetry,
            "/runs",
            {"run_id": run.run_id, "station_id": run.station_id, "disk_id": run.disk_id},
        )
        for stage in STAGES:
            for event in (e for e in run.events if e.stage == stage):
                body = event.model_dump(mode="json")
                self.post(self.telemetry, f"/runs/{run.run_id}/events", body)
                sim.events_sent += 1
                sim.last_event = body
                self.sleep(self.event_seconds)
            lines = run.logs[stage]
            for start in range(0, len(lines), LOG_BATCH):
                batch = lines[start : start + LOG_BATCH]
                self.post(
                    self.telemetry,
                    f"/runs/{run.run_id}/logs",
                    {"stage": stage, "first_line": start + 1, "lines": batch},
                )
                sim.lines_sent += len(batch)

        if scenario.ticket is not None:  # the requesting team writes in
            response = self.post(
                self.cases,
                "/cases",
                {
                    "requester_team": scenario.ticket.team,
                    "disk_id": run.disk_id,
                    "description": scenario.ticket.text,
                },
            )
            sim.ticket_case_id = response.json()["case_id"]

    def resend_last_event(self, sim: Simulation) -> int:
        """FR7: send the last event again. Telemetry must answer 200 'duplicate'."""
        if sim.last_event is None:
            raise ValueError("no event sent yet")
        response = self.telemetry.post(
            f"/runs/{sim.run_id}/events",
            json=sim.last_event,
            headers=self.auth | outgoing_headers(),
        )
        return response.status_code
