"""The Bedrock call, through the real anthropic SDK with a fake HTTP transport.

No network and no AWS account: the SDK signs the request with fake keys and the
transport answers like the Bedrock Messages API would.
"""

import json

import httpx2
import pytest
from fakes import an_investigation

from app.llm import AiUnavailableError, BedrockLLM

MODEL = "anthropic.claude-opus-5-5"
FALLBACK = "anthropic.claude-opus-4-8"


@pytest.fixture(autouse=True)
def fake_aws_keys(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAFAKEFAKEFAKE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "fake-secret")
    monkeypatch.delenv("AWS_PROFILE", raising=False)


def message(text: str, stop_reason: str = "end_turn", model: str = MODEL) -> dict:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1200, "output_tokens": 300},
    }


GOOD = json.dumps(an_investigation().model_dump())


class Bedrock:
    """Answers each request with the next queued reply and remembers the requests."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests: list[httpx2.Request] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx2.Response):
            return reply
        return httpx2.Response(200, json=reply)

    def llm(self, fallback: str = "") -> BedrockLLM:
        client = httpx2.Client(transport=httpx2.MockTransport(self.handle))
        return BedrockLLM(
            region="us-east-1",
            model=MODEL,
            effort="medium",
            timeout=20,
            fallback_model=fallback,
            http_client=client,
        )

    def body(self, i: int = 0) -> dict:
        return json.loads(self.requests[i].content)


def test_answer_is_parsed_into_the_schema():
    bedrock = Bedrock(message(GOOD))
    result = bedrock.llm().generate("system text", "user text")
    assert result.output == an_investigation()
    assert result.model == MODEL
    assert result.usage["input_tokens"] == 1200 and result.usage["output_tokens"] == 300


def test_request_shape():
    bedrock = Bedrock(message(GOOD))
    bedrock.llm().generate("system text", "user text")
    request = bedrock.requests[0]
    assert request.url.host == "bedrock-mantle.us-east-1.api.aws"
    assert request.headers["authorization"].startswith("AWS4-HMAC-SHA256")  # signed for AWS
    body = bedrock.body()
    assert body["model"] == MODEL
    assert body["system"] == "system text"
    assert body["messages"] == [{"role": "user", "content": "user text"}]
    assert body["thinking"] == {"type": "adaptive"}
    assert body["output_config"]["effort"] == "medium"
    schema = body["output_config"]["format"]
    assert schema["type"] == "json_schema"
    assert "evidence" in schema["schema"]["required"]


@pytest.mark.parametrize(
    "reply",
    [
        httpx2.ReadTimeout("slow"),
        httpx2.ConnectError("no route"),
        httpx2.Response(403, json={"message": "not authorized"}),
        httpx2.Response(429, json={"message": "slow down"}),
        httpx2.Response(500, json={"message": "boom"}),
        message("this is not json"),
        message(json.dumps({"summary": "missing fields"})),
        message(GOOD[:50], stop_reason="max_tokens"),
        message("", stop_reason="refusal"),
    ],
    ids=["timeout", "network", "403", "429", "500", "not-json", "wrong-shape", "cut", "refusal"],
)
def test_every_failure_is_ai_unavailable(reply):
    with pytest.raises(AiUnavailableError) as error:
        Bedrock(reply).llm().generate("s", "u")
    assert error.value.status_code == 503 and error.value.retryable


def test_no_hidden_retries_inside_the_20_seconds():
    bedrock = Bedrock(httpx2.Response(500, json={"message": "boom"}), message(GOOD))
    with pytest.raises(AiUnavailableError):
        bedrock.llm().generate("s", "u")
    assert len(bedrock.requests) == 1


def test_a_refusal_is_retried_on_the_fallback_model():
    bedrock = Bedrock(message("", stop_reason="refusal"), message(GOOD, model=FALLBACK))
    result = bedrock.llm(fallback=FALLBACK).generate("s", "u")
    assert [bedrock.body(i)["model"] for i in range(2)] == [MODEL, FALLBACK]
    assert result.output == an_investigation()


def test_refused_by_both_models_is_ai_unavailable():
    bedrock = Bedrock(message("", stop_reason="refusal"), message("", "refusal", FALLBACK))
    with pytest.raises(AiUnavailableError):
        bedrock.llm(fallback=FALLBACK).generate("s", "u")
    assert len(bedrock.requests) == 2
