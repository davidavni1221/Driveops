"""HTTP client for the Analyzer: AI investigations and the incident memory.

Spec §5: Cases → Analyzer waits up to 50 s: a retry means two model calls of up to 20 s.
Errors keep the Analyzer's own code, so the UI can tell "AI_UNAVAILABLE" (the model)
from "ANALYZER_UNAVAILABLE" (the service itself is down).
"""

import httpx

from shared.errors import AppError, DependencyUnavailableError, InvalidInputError, NotFoundError
from shared.request_id import outgoing_headers

TIMEOUT_SECONDS = 50


class AnalyzerClient:
    def __init__(
        self,
        base_url: str,
        transport: httpx.BaseTransport | None = None,
        timeout: float = TIMEOUT_SECONDS,
    ):
        self.http = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)

    def close(self) -> None:
        self.http.close()

    def _call(self, method: str, path: str, **kwargs):
        try:
            response = self.http.request(method, path, headers=outgoing_headers(), **kwargs)
        except httpx.TimeoutException as exc:
            raise DependencyUnavailableError(
                "the analyzer did not answer in time", code="ANALYZER_TIMEOUT"
            ) from exc
        except httpx.HTTPError as exc:
            raise DependencyUnavailableError(
                f"analyzer unavailable: {type(exc).__name__}", code="ANALYZER_UNAVAILABLE"
            ) from exc
        if response.status_code < 400:
            return response.json()
        try:
            error = response.json().get("error", {})
        except ValueError:
            error = {}
        code = error.get("code") or "ANALYZER_UNAVAILABLE"
        message = error.get("message") or f"analyzer answered {response.status_code}"
        if response.status_code == 404:
            raise NotFoundError(message, code=code)
        if response.status_code == 422:
            raise InvalidInputError(message, code=code)
        if response.status_code >= 500:
            raise DependencyUnavailableError(message, code=code)
        raise AppError(message, code=code)

    def investigate(self, request: dict) -> dict:
        return self._call("POST", "/analyses", json=request)

    def analyses(self, case_id: str) -> list[dict]:
        return self._call("GET", "/analyses", params={"case_id": case_id})

    def remember(self, incident: dict) -> dict:
        """Store a resolved case in the incident memory. Safe to repeat."""
        return self._call("POST", "/knowledge/incidents", json=incident)
