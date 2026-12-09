"""HTTP client for the Telemetry service (spec §4: Cases → Telemetry, 3 s timeout).

Cases never reads Telemetry's database; everything about runs comes through here.
Every call forwards X-Request-ID, so one request can be followed across services.
Any network problem becomes DependencyUnavailableError (503, retryable), so callers
can show "run data unavailable" instead of an empty result (spec §5).
"""

import httpx

from shared.errors import DependencyUnavailableError, InvalidInputError, NotFoundError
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
        if response.status_code == 422:
            # Our request was wrong (e.g. a bad line range): pass Telemetry's reason on.
            error = response.json().get("error", {})
            raise InvalidInputError(
                error.get("message", "invalid request"), code=error.get("code", "INVALID_INPUT")
            )
        if response.status_code >= 400:
            raise DependencyUnavailableError(
                f"telemetry answered {response.status_code}", code="TELEMETRY_UNAVAILABLE"
            )
        return response.json()

    def find_runs(self, disk_id: str) -> list[dict]:
        """Runs of one disk, newest first (a retry of the same disk is a new run)."""
        return self._get("/runs", {"disk_id": disk_id})

    def context(self, run_id: str) -> dict:
        """The run, its events and log line counts per stage."""
        return self._get(f"/runs/{run_id}/context")

    def logs(
        self,
        run_id: str,
        stage: str,
        from_line: int,
        to_line: int | None,
        search: dict | None = None,
    ) -> dict:
        """A line range, or with search (level / q / limit) the matching lines."""
        params = {"stage": stage, "from": from_line}
        if to_line is not None:
            params["to"] = to_line
        params |= {key: value for key, value in (search or {}).items() if value is not None}
        return self._get(f"/runs/{run_id}/logs", params)
