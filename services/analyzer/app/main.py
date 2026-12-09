"""Analyzer service: investigates a case using its logs and the incident memory."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from langfuse import Langfuse

from app import db
from app.api import router
from app.config import Settings
from app.knowledge import Knowledge
from app.llm import LLM, BedrockLLM
from app.ragflow import RagflowClient
from app.telemetry_client import TelemetryClient
from app.tracing import make_langfuse
from shared.errors import install_error_handlers
from shared.logging_config import configure_logging
from shared.request_id import RequestIdMiddleware

SERVICE = "analyzer"


def create_app(
    settings: Settings | None = None,
    ragflow: RagflowClient | None = None,
    telemetry: TelemetryClient | None = None,
    llm: LLM | None = None,
    clock: db.Clock = db.utc_now,
    langfuse: Langfuse | None = None,
) -> FastAPI:
    """Build the app. Tests pass fakes for RAGFlow, Telemetry and the model, and a
    Langfuse client that keeps its spans in memory."""
    settings = settings or Settings.from_env()
    ragflow = ragflow or RagflowClient(settings.ragflow_url, settings.ragflow_api_key)
    telemetry = telemetry or TelemetryClient(settings.telemetry_url)
    llm = llm or BedrockLLM(
        region=settings.aws_region,
        model=settings.llm_model,
        effort=settings.llm_effort,
        timeout=settings.llm_timeout_seconds,
        fallback_model=settings.llm_fallback_model,
    )

    langfuse = langfuse or make_langfuse(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.init_db(settings.db_path)
        yield
        langfuse.flush()  # send the spans still waiting in the background queue
        ragflow.close()
        telemetry.close()

    app = FastAPI(title="Analyzer", lifespan=lifespan)
    app.state.settings = settings
    app.state.clock = clock
    app.state.knowledge = Knowledge(ragflow, settings)
    app.state.telemetry = telemetry
    app.state.llm = llm
    app.state.langfuse = langfuse
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)
    app.include_router(router)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": SERVICE}

    return app


configure_logging(SERVICE)
app = create_app()
