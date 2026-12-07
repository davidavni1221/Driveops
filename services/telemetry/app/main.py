"""Telemetry service: runs, events, logs, stall detection, alerts (spec §4)."""

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import db
from app.api import router
from app.config import Settings
from app.detector import detector_loop
from shared.errors import install_error_handlers
from shared.logging_config import configure_logging
from shared.request_id import RequestIdMiddleware

SERVICE = "telemetry"


def create_app(settings: Settings | None = None, clock: db.Clock = db.utc_now) -> FastAPI:
    """Build the app. Tests pass their own settings (a temporary database) and a fake clock."""
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Startup: create tables and stations if they don't exist, start the workers.
        db.init_db(settings.db_path)
        workers = []
        if settings.run_workers:
            workers.append(asyncio.create_task(detector_loop(settings, clock)))
        yield
        # Shutdown: stop the workers.
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)

    app = FastAPI(title="Telemetry", lifespan=lifespan)
    app.state.settings = settings
    app.state.clock = clock
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)
    app.include_router(router)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": SERVICE}

    return app


configure_logging(SERVICE)
app = create_app()
