"""Langfuse: one trace per investigation, so you can see what happened inside it.

The trace has a span per step (fetch, extract, retrieve, generate, validate) with its
time, a short summary of what came in and out, and for the model call the tokens and
the cost. Langfuse sends the spans in the background; if it is down, investigations
still work, only the trace is missing.

Langfuse is built on OpenTelemetry, a standard for traces. That is why tests can give
it an in-memory "exporter" and read the spans back without any network.
"""

from langfuse import Langfuse
from opentelemetry.sdk.trace.export import SpanExporter

from app.config import Settings


def make_langfuse(settings: Settings, span_exporter: SpanExporter | None = None) -> Langfuse:
    """A real client when keys are set; otherwise a disabled one that records nothing."""
    enabled = bool(settings.langfuse_public_key and settings.langfuse_secret_key)
    return Langfuse(
        public_key=settings.langfuse_public_key or "disabled",
        secret_key=settings.langfuse_secret_key or "disabled",
        base_url=settings.langfuse_host,
        tracing_enabled=enabled,
        environment="drivetrace",
        span_exporter=span_exporter,
    )


def cost(usage: dict, settings: Settings) -> dict[str, float]:
    """Dollars for one model call, from its token counts."""
    tokens_in = usage.get("input_tokens", 0)
    tokens_out = usage.get("output_tokens", 0)
    cost_in = tokens_in * settings.llm_price_input / 1_000_000
    cost_out = tokens_out * settings.llm_price_output / 1_000_000
    return {
        "input": round(cost_in, 6),
        "output": round(cost_out, 6),
        "total": round(cost_in + cost_out, 6),
    }
