"""HTTP client for the Telemetry service (spec §4: Cases → Telemetry, 3 s timeout).

Cases never reads Telemetry's database; everything about runs comes through here.
Every call forwards X-Request-ID, so one request can be followed across services.
Any network problem becomes DependencyUnavailableError (503, retryable), so callers
can show "run data unavailable" instead of an empty result (spec §5).
"""

import httpx

from shared.errors import DependencyUnavailableError, NotFoundError
from shared.request_id import outgoing_headers

TIMEOUT_SECONDS = 3


class TelemetryClient:
    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None):
        # transport: tests pass httpx.MockTransport to answer without a real server.
        self.http = httpx.Client(base_url=base_url, timeout=TIMEOUT_SECONDS, transport=transport)

    def close(self) -> None:
        self.http.close()

    def _get(self, path: str, params: dict | None = None):
        try:
            response = self.http.get(path, params=params, headers=outgoing_headers())
        except httpx.HTTPError as exc:  # timeout, connection refused, DNS, ...
            raise DependencyUnavailableError(
                f"telemetry unavailable: {type(exc).__name__}", code="TELEMETRY_UNAVAILABLE"
            ) from exc
        if response.status_code == 404:
            raise NotFoundError(f"telemetry: {path} not found", code="RUN_NOT_FOUND")
        if response.status_code >= 400:
            raise DependencyUnavailableError(
                f"telemetry answered {response.status_code}", code="TELEMETRY_UNAVAILABLE"
            )
        return response.json()

    def find_runs(self, disk_id: str) -> list[dict]:
        """Runs of one disk, newest first (a retry of the same disk is a new run)."""
        return self._get("/runs", {"disk_id": disk_id})
