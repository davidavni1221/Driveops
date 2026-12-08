"""Cases service: the alert + ticket queue, case handling and the UI (spec §4)."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import db
from app.api import router
from app.config import Settings
from app.telemetry_client import TelemetryClient
from shared.errors import install_error_handlers
from shared.logging_config import configure_logging
from shared.request_id import RequestIdMiddleware

SERVICE = "cases"


def create_app(
    settings: Settings | None = None,
    clock: db.Clock = db.utc_now,
    telemetry: TelemetryClient | None = None,
) -> FastAPI:
    """Build the app. Tests pass their own settings (a temporary database), a fake clock
    and a Telemetry client that answers without a real server."""
    settings = settings or Settings.from_env()
    telemetry = telemetry or TelemetryClient(settings.telemetry_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.init_db(settings.db_path)
        yield
        telemetry.close()

    app = FastAPI(title="Cases", lifespan=lifespan)
    app.state.settings = settings
    app.state.clock = clock
    app.state.telemetry = telemetry
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)
    app.include_router(router)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": SERVICE}

    return app


configure_logging(SERVICE)
app = create_app()
