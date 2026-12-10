"""Fakes for the Analyzer's other dependencies: Telemetry (HTTP) and the model."""

import re

import httpx

from app.llm import Evidence, Generation, Investigation, Owner
from app.telemetry_client import TelemetryClient


class FakeTelemetry:
    """Serves runs built by the simulator's generator, like the real Telemetry would."""

    def __init__(self, runs=()):
        self.runs = {run.run_id: run for run in runs}
        self.down = False
        self.requests: list[httpx.Request] = []

    def client(self) -> TelemetryClient:
        return TelemetryClient("http://telemetry", transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        match = re.fullmatch(r"/runs/([^/]+)/(context|logs)", request.url.path)
        run = self.runs.get(match.group(1)) if match else None
        if run is None:
            return httpx.Response(404, json={"error": {"code": "RUN_NOT_FOUND"}})
        if match.group(2) == "context":
            logs = {
                stage: {"total_lines": len(lines), "last_ts": None}
                for stage, lines in run.logs.items()
            }
            body = {
                "run": {"run_id": run.run_id, "station_id": run.station_id, "disk_id": run.disk_id},
                "events": [],
                "logs": logs,
            }
            return httpx.Response(200, json=body)
        params = request.url.params
        stage, start, end = params["stage"], int(params["from"]), int(params["to"])
        assert end - start + 1 <= 2000, "Telemetry refuses more than 2,000 lines"
        lines = run.logs[stage][start - 1 : end]
        page = [
            {"line_no": start + i, "ts": "", "level": "", "component": "", "text": text}
            for i, text in enumerate(lines)
        ]
        return httpx.Response(200, json={"run_id": run.run_id, "stage": stage, "lines": page})


def an_investigation(**changes) -> Investigation:
    answer = Investigation(
        summary="The rear camera recorded nothing.",
        failed_stage="VEHICLE",
        evidence=[Evidence(stage="UPLOAD", line=1, quote="upload started")],
        ruled_out=[],
        hypotheses=[],
        missing_evidence=[],
        next_checks=["Check the rear camera cable"],
        suggested_owner=Owner(team="Vehicle", reason="The sensor is in the car"),
        reply_draft="The rear camera did not record on this drive.",
        runbook_refs=[],
        past_cases=[],
    )
    return answer.model_copy(update=changes)


class FakeLLM:
    """Records the prompts and returns the queued answers in order (the last one repeats),
    or raises a given error."""

    def __init__(self, *answers: Investigation, error: Exception | None = None):
        self.answers = list(answers) or [an_investigation()]
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def generate(self, system: str, user: str) -> Generation:
        self.calls.append((system, user))
        if self.error:
            raise self.error
        answer = self.answers[min(len(self.calls), len(self.answers)) - 1]
        return Generation(answer, "fake-model", {"input_tokens": 100, "output_tokens": 10})
