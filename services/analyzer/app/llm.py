"""Step 3 of an investigation: Claude on Amazon Bedrock writes the answer.

The answer has a fixed shape (Investigation below). We send that shape to the API as a
JSON schema ("structured output"), so the model can only answer with JSON that fits it.
Whether the content is *true* (the cited lines exist) is checked by our own code later.

Any failure (timeout, network, AWS credentials, refusal, cut-off answer) becomes
AI_UNAVAILABLE: the operator keeps working by hand (spec §6).
"""

import time
from dataclasses import dataclass, field
from typing import Literal, Protocol

import anthropic
from pydantic import BaseModel, Field

from shared.errors import DependencyUnavailableError

LogStage = Literal["COPY", "UPLOAD", "PIPELINE"]
Team = Literal["Vehicle", "Station Support", "Infrastructure", "Data Engineering", "Unknown"]


class AiUnavailableError(DependencyUnavailableError):
    code = "AI_UNAVAILABLE"


# --- the answer -----------------------------------------------------------------


class Evidence(BaseModel):
    stage: LogStage
    line: int = Field(description="Line number exactly as shown in the logs block")
    quote: str = Field(description="Exact text copied from that line, at least a few words")


class RuledOut(BaseModel):
    stage: LogStage
    reason: str = Field(description="Why this stage is healthy, from the facts or a line")


class Owner(BaseModel):
    team: Team
    reason: str


class Investigation(BaseModel):
    summary: str = Field(description="What happened, in two or three sentences")
    failed_stage: Literal["VEHICLE", "COPY", "UPLOAD", "PIPELINE", "UNKNOWN"]
    evidence: list[Evidence] = Field(description="The lines that prove the cause")
    ruled_out: list[RuledOut]
    hypotheses: list[str] = Field(description="Other possible causes, if any")
    missing_evidence: list[str] = Field(description="What would be needed to be sure")
    next_checks: list[str]
    suggested_owner: Owner
    reply_draft: str = Field(description="A short reply to the requester")
    runbook_refs: list[str] = Field(description="Ids of runbook sections used, as given")
    past_cases: list[str] = Field(description="Ids of past cases that match, as given")


# The JSON schema sent to the API, in the form it accepts.
SCHEMA = anthropic.transform_schema(Investigation)


# --- the model call --------------------------------------------------------------


@dataclass
class Generation:
    output: Investigation
    model: str
    usage: dict = field(default_factory=dict)


class LLM(Protocol):
    def generate(self, system: str, user: str) -> Generation: ...


class BedrockLLM:
    """Claude through the Bedrock Messages API (the "Mantle" endpoint).

    Credentials: the standard AWS chain (IAM role on EC2, or your AWS profile locally).
    """

    def __init__(
        self,
        *,
        region: str,
        model: str,
        effort: str,
        timeout: float,
        fallback_model: str = "",
        http_client=None,
    ):
        middleware = []
        if fallback_model:
            # If the model declines (a safety refusal), the SDK re-sends the request to
            # the fallback model, inside the same call.
            middleware.append(anthropic.BetaRefusalFallbackMiddleware([{"model": fallback_model}]))
        # max_retries=0: the 20 s limit is for the whole call, not per attempt.
        # http_client: tests pass one with a fake transport (no network, no AWS).
        self.client = anthropic.AnthropicBedrockMantle(
            aws_region=region,
            timeout=timeout,
            max_retries=0,
            middleware=middleware,
            http_client=http_client,
        )
        self.model = model
        self.effort = effort

    def generate(self, system: str, user: str) -> Generation:
        started = time.monotonic()
        try:
            # create(), not parse(): the refusal fallback must see a refused answer
            # before anything tries to read it as JSON. We validate the JSON ourselves.
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=system,
                messages=[{"role": "user", "content": user}],
                thinking={"type": "adaptive"},
                output_config={
                    "effort": self.effort,
                    "format": {"type": "json_schema", "schema": SCHEMA},
                },
            )
        except anthropic.APITimeoutError as exc:
            raise AiUnavailableError("the model did not answer in time") from exc
        except anthropic.APIConnectionError as exc:
            raise AiUnavailableError("cannot reach Bedrock") from exc
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            raise AiUnavailableError("Bedrock refused our AWS credentials") from exc
        except anthropic.RateLimitError as exc:
            raise AiUnavailableError("Bedrock rate limit, try again later") from exc
        except anthropic.APIStatusError as exc:
            raise AiUnavailableError(f"Bedrock answered {exc.status_code}") from exc
        except anthropic.AnthropicError as exc:
            raise AiUnavailableError(f"Bedrock call failed: {type(exc).__name__}") from exc

        if response.stop_reason == "refusal":
            raise AiUnavailableError("the model declined this request")
        if response.stop_reason == "max_tokens":
            raise AiUnavailableError("the model answer was cut off")
        text = "".join(block.text for block in response.content if block.type == "text")
        try:
            output = Investigation.model_validate_json(text)
        except ValueError as exc:
            raise AiUnavailableError("the model answer does not fit the schema") from exc
        return Generation(
            output=output,
            model=response.model,
            usage={
                "input_tokens": response.usage.input_tokens,
                "output_tokens": response.usage.output_tokens,
                "seconds": round(time.monotonic() - started, 2),
            },
        )
