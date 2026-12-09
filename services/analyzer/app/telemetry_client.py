"""HTTP client for the Telemetry service: the run and its three stage logs.

Same rules as in Cases: 3 s timeout, X-Request-ID forwarded, a network problem becomes
TELEMETRY_UNAVAILABLE (503, retryable), an unknown run becomes 404 RUN_NOT_FOUND.
"""

import httpx

from shared.errors import DependencyUnavailableError, NotFoundError
from shared.request_id import outgoing_headers

TIMEOUT_SECONDS = 3
PAGE = 2000  # Telemetry returns at most 2,000 lines per request
STAGES = ("COPY", "UPLOAD", "PIPELINE")


class TelemetryClient:
    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None):
        self.http = httpx.Client(base_url=base_url, timeout=TIMEOUT_SECONDS, transport=transport)

    def close(self) -> None:
        self.http.close()

    def _get(self, path: str, params: dict | None = None):
        try:
            response = self.http.get(path, params=params, headers=outgoing_headers())
        except httpx.HTTPError as exc:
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

    def context(self, run_id: str) -> dict:
        return self._get(f"/runs/{run_id}/context")

    def all_logs(self, run_id: str, context: dict) -> dict[str, list[str]]:
        """Every line of every stage, in order. A 3,000-line stage takes two requests."""
        logs: dict[str, list[str]] = {}
        for stage in STAGES:
            total = context.get("logs", {}).get(stage, {}).get("total_lines", 0)
            lines: list[str] = []
            for start in range(1, total + 1, PAGE):
                params = {"stage": stage, "from": start, "to": min(start + PAGE - 1, total)}
                page = self._get(f"/runs/{run_id}/logs", params)
                lines.extend(line["text"] for line in page["lines"])
            logs[stage] = lines
        return logs
