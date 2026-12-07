"""Cases service. Endpoints are added in later milestones; for now only /health."""

from fastapi import FastAPI

from shared.errors import install_error_handlers
from shared.logging_config import configure_logging
from shared.request_id import RequestIdMiddleware

SERVICE = "cases"

configure_logging(SERVICE)

app = FastAPI(title="Cases")
app.add_middleware(RequestIdMiddleware)
install_error_handlers(app)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": SERVICE}
