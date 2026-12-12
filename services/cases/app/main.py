"""Cases service: the alert + ticket queue, case handling and the UI (spec §4)."""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import db
from app.analyzer_client import AnalyzerClient
from app.api import router
from app.config import Settings
from app.consumer import Receiver, SqsReceiver, consumer_loop
from app.simulator_client import SimulatorClient
from app.telemetry_client import TelemetryClient
from shared.errors import install_error_handlers
from shared.logging_config import configure_logging
from shared.request_id import RequestIdMiddleware


class UiFiles(StaticFiles):
    """The UI files, with "Cache-Control: no-cache": the browser may keep a copy but must
    ask first if it changed (a cheap 304 when not). Without it, after a deploy the
    browser kept running the old app.js until a hard refresh."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


SERVICE = "cases"
STATIC = Path(__file__).parent / "static"
logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    clock: db.Clock = db.utc_now,
    telemetry: TelemetryClient | None = None,
    receiver: Receiver | None = None,
    simulator: SimulatorClient | None = None,
    analyzer: AnalyzerClient | None = None,
) -> FastAPI:
    """Build the app. Tests pass their own settings (a temporary database), a fake clock,
    Telemetry/simulator clients that answer without real servers and a fake SQS receiver."""
    settings = settings or Settings.from_env()
    telemetry = telemetry or TelemetryClient(settings.telemetry_url)
    simulator = simulator or SimulatorClient(settings.simulator_url)
    analyzer = analyzer or AnalyzerClient(
        settings.analyzer_url, timeout=settings.analyzer_timeout_seconds
    )
    if receiver is None and settings.sqs_queue_url:
        receiver = SqsReceiver(
            settings.sqs_queue_url, settings.aws_region, settings.sqs_wait_seconds
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.init_db(settings.db_path)
        workers = []
        if settings.run_workers:
            if receiver is not None:
                workers.append(asyncio.create_task(consumer_loop(settings, clock, receiver)))
            else:
                logger.warning("SQS_QUEUE_URL not set: alerts will not arrive")
        yield
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        telemetry.close()
        simulator.close()
        analyzer.close()

    app = FastAPI(title="Cases", lifespan=lifespan)
    app.state.settings = settings
    app.state.clock = clock
    app.state.telemetry = telemetry
    app.state.simulator = simulator
    app.state.analyzer = analyzer
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)
    app.include_router(router)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": SERVICE}

    # The UI: static files, no build step. They hold no data; every API call needs a login.
    app.mount("/ui", UiFiles(directory=STATIC, html=True), name="ui")

    @app.get("/", include_in_schema=False)
    def home() -> RedirectResponse:
        return RedirectResponse("/ui/")

    return app


configure_logging(SERVICE)
app = create_app()
