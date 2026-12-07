"""One error format for every service (spec §5).

Every error response has this body:
    {"error": {"code": "...", "message": "...", "request_id": "...", "retryable": false}}

Services raise AppError (or a subclass) and call install_error_handlers(app) once.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class AppError(Exception):
    """An expected error that maps to an HTTP status and a stable code."""

    status_code = 400
    code = "BAD_REQUEST"
    retryable = False

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code


class InvalidInputError(AppError):
    """Well-formed input that breaks a rule, e.g. an unknown station."""

    status_code = 422
    code = "INVALID_INPUT"


class UnauthorizedError(AppError):
    """Missing or wrong credentials."""

    status_code = 401
    code = "UNAUTHORIZED"


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"


class ConflictError(AppError):
    """Illegal state transition, or the same ID sent with different content."""

    status_code = 409
    code = "CONFLICT"


class DependencyUnavailableError(AppError):
    """Another service, SQS or the LLM is down or timed out. The caller may retry."""

    status_code = 503
    code = "DEPENDENCY_UNAVAILABLE"
    retryable = True


def error_body(code: str, message: str, request_id: str | None, retryable: bool) -> dict:
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": request_id,
            "retryable": retryable,
        }
    }


def _request_id(request: Request) -> str | None:
    # Set by RequestIdMiddleware. None if the app does not use it.
    return getattr(request.state, "request_id", None)


def _error_response(
    request: Request, status: int, code: str, message: str, retryable: bool
) -> JSONResponse:
    rid = _request_id(request)
    # The 500 handler runs outside the middleware, so the header is set here too.
    headers = {"X-Request-ID": rid} if rid else None
    return JSONResponse(
        status_code=status, content=error_body(code, message, rid, retryable), headers=headers
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return _error_response(request, exc.status_code, exc.code, exc.message, exc.retryable)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Keep only where and what, so the message stays short and readable.
        details = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        return _error_response(request, 422, "VALIDATION_ERROR", details, False)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Covers FastAPI's own errors, e.g. an unknown URL (404) or wrong method (405).
        code = "NOT_FOUND" if exc.status_code == 404 else f"HTTP_{exc.status_code}"
        return _error_response(request, exc.status_code, code, str(exc.detail), False)

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        # A bug. Log the full traceback, but never send it to the client.
        logger.exception("unhandled error")
        return _error_response(request, 500, "INTERNAL_ERROR", "internal error", False)
