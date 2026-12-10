"""Simulator service (spec §2): replaces stations, pipeline and requesting teams.

Not exposed to the outside: the simulator panel in the UI reaches it through Cases.
"""

import random
import threading
from typing import Annotated, Literal

import httpx
from fastapi import FastAPI, Path
from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings
from app.sender import Sender, Simulation
from generator.build import generate
from generator.models import load_all
from shared.errors import ConflictError, NotFoundError, install_error_handlers
from shared.logging_config import configure_logging
from shared.request_id import RequestIdMiddleware

SERVICE = "simulator"


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    station_id: Literal["S1", "S2", "S3"] = "S1"
    seed: int | None = Field(default=None, ge=0, description="None → a random seed")
    # Seconds of driving on the disk: about the length of each of the two logs.
    lines: int = Field(default=3000, ge=50, le=20000)
    count: int = Field(default=1, ge=1, le=10, description="e.g. 10 healthy background runs")


def create_app(
    settings: Settings | None = None,
    transport: httpx.BaseTransport | None = None,
    background: bool = True,
) -> FastAPI:
    """transport: tests answer Telemetry/Cases calls without servers.
    background=False: run the simulation before returning (tests)."""
    settings = settings or Settings.from_env()
    scenarios = load_all()
    simulations: dict[str, Simulation] = {}
    sender = Sender(
        httpx.Client(base_url=settings.telemetry_url, timeout=5, transport=transport),
        httpx.Client(base_url=settings.cases_url, timeout=5, transport=transport),
        settings.station_token,
        settings.event_seconds,
    )

    app = FastAPI(title="Simulator")
    app.state.simulations = simulations
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": SERVICE}

    @app.get("/scenarios")
    def list_scenarios() -> list[dict]:
        return [
            {"name": s.name, "type": s.type, "description": s.description.strip()}
            for s in scenarios.values()
        ]

    @app.post("/scenarios/{name}/start", status_code=202)
    def start(
        name: Annotated[str, Path(pattern=r"^[a-z0-9_]+$")], body: StartRequest | None = None
    ) -> list[dict]:
        """Start a scenario. 202: it runs in the background; poll /simulations/{run_id}."""
        body = body or StartRequest()
        scenario = scenarios.get(name)
        if scenario is None:
            raise NotFoundError(f"no scenario {name}", code="SCENARIO_NOT_FOUND")
        first_seed = body.seed if body.seed is not None else random.randrange(1, 10**6)

        started = []
        for i in range(body.count):
            seed = first_seed + i
            # Background runs get their own disk; a failure scenario keeps its story's disk.
            disk = f"D-{seed:06d}" if scenario.type == "healthy" else None
            run = generate(
                scenario, seed, lines=body.lines, station_id=body.station_id, disk_id=disk
            )
            if run.run_id in simulations:
                raise ConflictError(f"{run.run_id} was already started", code="RUN_EXISTS")
            sim = Simulation(
                run.run_id, name, run.disk_id, run.station_id, events_total=len(run.events)
            )
            simulations[run.run_id] = sim
            if background:
                threading.Thread(target=sender.run, args=(run, scenario, sim), daemon=True).start()
            else:
                sender.run(run, scenario, sim)
            started.append(_public(sim))
        return started

    @app.get("/simulations")
    def list_simulations() -> list[dict]:
        return [_public(sim) for sim in reversed(simulations.values())]

    @app.get("/simulations/{run_id}")
    def get_simulation(run_id: str) -> dict:
        return _public(_find(simulations, run_id))

    @app.post("/simulations/{run_id}/duplicate")
    def duplicate(run_id: str) -> dict:
        """FR7: re-send the last event. Telemetry should answer 200 (duplicate, no change)."""
        sim = _find(simulations, run_id)
        if sim.last_event is None:
            raise ConflictError("no event sent yet", code="NOTHING_TO_RESEND")
        status = sender.resend_last_event(sim)
        return {
            "run_id": run_id,
            "event_id": sim.last_event["event_id"],
            "telemetry_status": status,
        }

    return app


def _find(simulations: dict[str, Simulation], run_id: str) -> Simulation:
    if run_id not in simulations:
        raise NotFoundError(f"no simulation {run_id}", code="SIMULATION_NOT_FOUND")
    return simulations[run_id]


def _public(sim: Simulation) -> dict:
    return {k: v for k, v in vars(sim).items() if k != "last_event"}


configure_logging(SERVICE)
app = create_app()
