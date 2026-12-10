"""Langfuse traces, read back from an in-memory exporter (nothing is sent anywhere).

Langfuse is built on OpenTelemetry: each step is a "span" with attributes. Here the
real Langfuse client writes its spans to InMemorySpanExporter instead of the network.
"""

import itertools
import json

import pytest
from fake_ragflow import FakeRagflow
from fakes import FakeLLM, FakeTelemetry, an_investigation
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from test_analyses import a_request, citing

from app.config import Settings
from app.llm import AiUnavailableError, Evidence
from app.main import create_app
from app.tracing import cost, make_langfuse

STEPS = ["fetch", "extract", "retrieve", "generate", "validate"]
_keys = itertools.count()


def attr(span, name):
    value = span.attributes.get(f"langfuse.observation.{name}")
    return json.loads(value) if isinstance(value, str) and value[:1] in "{[" else value


def meta(span, name):
    return json.loads(span.attributes[f"langfuse.observation.metadata.{name}"])


@pytest.fixture
def world(generated):
    run = generated("rear_cam_missing", seed=3)
    # A fresh key per test: Langfuse keeps one client per public key in the process.
    n = next(_keys)
    settings = Settings(
        ragflow_api_key="test-key", langfuse_public_key=f"pk-test-{n}", langfuse_secret_key="sk"
    )
    exporter = InMemorySpanExporter()
    return {
        "run": run,
        "settings": settings,
        "exporter": exporter,
        "langfuse": make_langfuse(settings, span_exporter=exporter),
        "telemetry": FakeTelemetry([run]),
        "ragflow": FakeRagflow(),
        "llm": FakeLLM(citing(run, "MANIFEST sensor=rear_cam files=0")),
    }


@pytest.fixture
def client(world):
    app = create_app(
        world["settings"],
        ragflow=world["ragflow"].client(),
        telemetry=world["telemetry"].client(),
        llm=world["llm"],
        langfuse=world["langfuse"],
    )
    with TestClient(app) as c:
        c.post("/knowledge/seed")
        yield c


def spans(world) -> list:
    world["langfuse"].flush()
    return list(world["exporter"].get_finished_spans())


def by_name(world) -> dict:
    out = {}
    for span in spans(world):
        out.setdefault(span.name, []).append(span)
    return out


def test_one_trace_with_a_span_per_step(client, world):
    analysis = client.post("/analyses", json=a_request(world)).json()
    found = spans(world)
    root = next(s for s in found if s.name == "investigation")
    # The root may itself sit under Starlette's HTTP request span, which Langfuse
    # does not export; what matters is that every step hangs under "investigation".
    children = sorted(
        (s for s in found if s.parent and s.parent.span_id == root.context.span_id),
        key=lambda s: s.start_time,
    )
    assert [s.name for s in children] == STEPS
    assert len(found) == len(STEPS) + 1  # nothing else was exported
    assert {s.context.trace_id for s in found} == {root.context.trace_id}
    # The stored analysis points to its trace.
    assert analysis["trace_id"] == format(root.context.trace_id, "032x")
    assert attr(root, "output")["analysis_id"] == analysis["id"]
    assert meta(root, "case_id") == "C-7"
    assert root.attributes["langfuse.version"] == analysis["prompt_version"]


def test_generation_has_model_tokens_and_cost(client, world):
    client.post("/analyses", json=a_request(world))
    (generate,) = by_name(world)["generate"]
    assert attr(generate, "type") == "generation"
    assert attr(generate, "model.name") == "fake-model"
    assert attr(generate, "usage_details") == {"input": 100, "output": 10}
    expected = cost({"input_tokens": 100, "output_tokens": 10}, world["settings"])
    assert attr(generate, "cost_details") == expected
    prompt = attr(generate, "input")
    assert prompt[0]["role"] == "system" and "<logs>" in prompt[1]["content"]


def test_step_outputs_are_summaries(client, world):
    client.post("/analyses", json=a_request(world))
    steps = {name: s[0] for name, s in by_name(world).items()}
    fetched = attr(steps["fetch"], "output")
    assert set(fetched) == {"UPLOAD", "PIPELINE"} and all(n > 3000 for n in fetched.values())
    assert "empty_sensor:rear_cam" in attr(steps["extract"], "output")["fingerprint"]
    retrieved = attr(steps["retrieve"], "output")
    assert retrieved["available"] and retrieved["seen_before"]
    assert attr(steps["validate"], "output") == {"valid": True, "problems": []}


def test_retry_shows_two_attempts(client, world):
    bad = an_investigation(evidence=[Evidence(stage="UPLOAD", line=99999, quote="made up line")])
    world["llm"].answers = [bad, world["llm"].answers[0]]
    analysis = client.post("/analyses", json=a_request(world)).json()
    names = by_name(world)
    assert [meta(s, "attempt") for s in names["generate"]] == [1, 2]
    first, second = sorted(names["validate"], key=lambda s: s.start_time)
    assert attr(first, "level") == "WARNING" and not attr(first, "output")["valid"]
    assert attr(second, "output")["valid"]
    assert (
        analysis["usage"]["cost_usd"]
        == cost({"input_tokens": 200, "output_tokens": 20}, world["settings"])["total"]
    )


def test_model_failure_is_marked_in_the_trace(client, world):
    world["llm"].error = AiUnavailableError("the model did not answer in time")
    assert client.post("/analyses", json=a_request(world)).status_code == 503
    names = by_name(world)
    (root,) = names["investigation"]
    assert attr(root, "level") == "ERROR"
    assert attr(root, "status_message").startswith("AI_UNAVAILABLE")
    assert attr(names["generate"][0], "level") == "ERROR"
    assert "validate" not in names


def test_memory_down_is_a_warning(client, world):
    world["ragflow"].down = True
    assert client.post("/analyses", json=a_request(world)).status_code == 201
    (retrieve,) = by_name(world)["retrieve"]
    assert attr(retrieve, "level") == "WARNING"
    assert attr(retrieve, "output") == {"available": False}


def test_without_keys_there_is_no_trace(generated):
    run = generated("rear_cam_missing", seed=3)
    exporter = InMemorySpanExporter()
    settings = Settings(ragflow_api_key="test-key")
    app = create_app(
        settings,
        ragflow=FakeRagflow().client(),
        telemetry=FakeTelemetry([run]).client(),
        llm=FakeLLM(citing(run, "MANIFEST sensor=rear_cam files=0")),
        langfuse=make_langfuse(settings, span_exporter=exporter),
    )
    with TestClient(app) as client:
        analysis = client.post("/analyses", json=a_request({"run": run})).json()
    assert analysis["status"] == "VALIDATED" and analysis["trace_id"] is None
    assert exporter.get_finished_spans() == ()


def test_cost_uses_the_configured_prices():
    settings = Settings(llm_price_input=4.0, llm_price_output=20.0)
    assert cost({"input_tokens": 1_000_000, "output_tokens": 100_000}, settings) == {
        "input": 4.0,
        "output": 2.0,
        "total": 6.0,
    }
