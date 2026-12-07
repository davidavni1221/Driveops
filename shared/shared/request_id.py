"""X-Request-ID: one ID that follows a request through every service (spec §8).

- Incoming request without a valid ID → generate one.
- The ID is returned in the response header and in every error body.
- While the request runs, current_request_id() returns it, so logs and
  outgoing HTTP calls can carry it (use outgoing_headers()).
"""

import re
import uuid
from contextvars import ContextVar

from starlette.types import ASGIApp, Message, Receive, Scope, Send

HEADER = "X-Request-ID"

# Accept only short, plain IDs from callers. Anything else is replaced, so a
# client cannot inject newlines or huge strings into our logs.
_VALID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


def current_request_id() -> str | None:
    return _request_id.get()


def outgoing_headers() -> dict[str, str]:
    """Headers to add to a call to another service, so the ID is forwarded."""
    rid = current_request_id()
    return {HEADER: rid} if rid else {}


def _pick_id(scope: Scope) -> str:
    for name, value in scope.get("headers", []):
        if name == HEADER.lower().encode():
            candidate = value.decode("latin-1")
            if _VALID.match(candidate):
                return candidate
    return uuid.uuid4().hex


class RequestIdMiddleware:
    """Plain ASGI middleware (no BaseHTTPMiddleware), so it works with streaming too."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        rid = _pick_id(scope)
        # request.state.request_id is read by the error handlers.
        scope.setdefault("state", {})["request_id"] = rid
        token = _request_id.set(rid)

        async def send_with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [h for h in message.get("headers", []) if h[0] != HEADER.lower().encode()]
                headers.append((HEADER.lower().encode(), rid.encode()))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_header)
        finally:
            _request_id.reset(token)
