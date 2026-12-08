"""Proxy to the simulator, for the simulator panel in the UI (the simulator is internal)."""

import httpx

from shared.errors import DependencyUnavailableError
from shared.request_id import outgoing_headers


class SimulatorClient:
    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None):
        self.http = httpx.Client(base_url=base_url, timeout=5, transport=transport)

    def close(self) -> None:
        self.http.close()

    def forward(self, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
        """(status, JSON body). The simulator's own errors (404, 409, 422) pass through."""
        try:
            response = self.http.request(method, path, json=body, headers=outgoing_headers())
        except httpx.HTTPError as exc:
            raise DependencyUnavailableError(
                f"simulator unavailable: {type(exc).__name__}", code="SIMULATOR_UNAVAILABLE"
            ) from exc
        if response.status_code >= 500:
            raise DependencyUnavailableError(
                f"simulator answered {response.status_code}", code="SIMULATOR_UNAVAILABLE"
            )
        return response.status_code, response.json()
