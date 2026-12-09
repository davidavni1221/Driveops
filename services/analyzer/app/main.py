"""Analyzer service: investigates a case using its logs and the incident memory."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import router
from app.config import Settings
from app.knowledge import Knowledge
from app.ragflow import RagflowClient
from shared.errors import install_error_handlers
from shared.logging_config import configure_logging
from shared.request_id import RequestIdMiddleware

SERVICE = "analyzer"


def create_app(settings: Settings | None = None, ragflow: RagflowClient | None = None) -> FastAPI:
    """Build the app. Tests pass a RAGFlow client that talks to a fake, not a real server."""
    settings = settings or Settings.from_env()
    ragflow = ragflow or RagflowClient(settings.ragflow_url, settings.ragflow_api_key)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        ragflow.close()

    app = FastAPI(title="Analyzer", lifespan=lifespan)
    app.state.settings = settings
    app.state.knowledge = Knowledge(ragflow, settings)
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)
    app.include_router(router)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": SERVICE}

    return app


configure_logging(SERVICE)
app = create_app()
