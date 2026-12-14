"""The Gemini client, against a stand-in for the SDK. No request leaves the machine.

Responses are built with the SDK's own types, so a renamed field shows up here. Request shapes
follow https://ai.google.dev/gemini-api/docs/function-calling (Interactions API, stateless
mode), read on 12 Dec 2026.
"""

import json
from types import SimpleNamespace
from typing import Any

import httpx2 as httpx
import pytest
from google.genai import errors as public_errors
from google.genai._gaos.errors.genaierror import GenAiError
from google.genai._gaos.types.interactions.interaction import Interaction

from app.agent.llm.base import (
    KeyRejected,
    LLMError,
    ModelTurn,
    RateLimited,
    ToolResult,
    ToolSpec,
    UserText,
)
from app.agent.llm.gemini import GeminiClient

pytestmark = pytest.mark.anyio

SPEC = ToolSpec(
    "get_trades",
    "An account's trades.",
    {
        "type": "object",
        "properties": {"account_id": {"type": "string"}},
        "required": ["account_id"],
    },
)


def interaction(**values: Any) -> Interaction:
    return Interaction.model_validate({"status": "completed", "id": "int_1", **values})


def text(words: str) -> dict[str, Any]:
    """A model output step. The SDK derives `output_text` from these, not from the field."""
    return {"type": "model_output", "content": [{"type": "text", "text": words}]}


class FakeInteractions:
    def __init__(self, *responses: Interaction | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Interaction:
        self.requests.append(kwargs)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def client(*responses: Interaction | Exception) -> tuple[GeminiClient, FakeInteractions]:
    interactions = FakeInteractions(*responses)
    sdk = SimpleNamespace(aio=SimpleNamespace(interactions=interactions))
    return GeminiClient("unused", "gemini-4-hydrogen", client=sdk), interactions


FUNCTION_CALL = {
    "type": "function_call",
    "id": "fc_1",
    "name": "get_trades",
    "arguments": {"account_id": "acc_a"},
}

CALL = interaction(
    steps=[
        {"type": "thought", "signature": "sig_abc"},
        FUNCTION_CALL,
    ],
    usage={"total_input_tokens": 1200, "total_output_tokens": 30, "total_thought_tokens": 70},
)


async def test_a_function_call_becomes_a_tool_call() -> None:
    gemini, _ = client(CALL)

    turn = await gemini.next_turn("system", [UserText("go")], [SPEC])

    (call,) = turn.tool_calls
    assert (call.call_id, call.name) == ("fc_1", "get_trades")
    assert call.arguments == {"account_id": "acc_a"}
    assert turn.input_tokens == 1200
    # Thinking is billed as output, so it is counted with it.
    assert turn.output_tokens == 100
    assert turn.raw == [
        {"type": "thought", "signature": "sig_abc"},
        FUNCTION_CALL,
    ]


async def test_the_request_is_stateless_and_carries_system_prompt_and_tools() -> None:
    gemini, sdk = client(CALL)

    await gemini.next_turn("You investigate fraud.", [UserText("go")], [SPEC])

    (request,) = sdk.requests
    assert request["model"] == "gemini-4-hydrogen"
    # Nothing is kept on the provider's side; the whole conversation is sent each time.
    assert request["store"] is False
    assert request["system_instruction"] == "You investigate fraud."
    assert request["tools"] == [
        {
            "type": "function",
            "name": "get_trades",
            "description": "An account's trades.",
            "parameters": SPEC.parameters,
        }
    ]
    assert request["input"] == [{"type": "user_input", "content": [{"type": "text", "text": "go"}]}]


async def test_earlier_turns_and_tool_results_are_sent_back_as_steps() -> None:
    gemini, sdk = client(CALL, interaction(steps=[text("done")]))
    first = await gemini.next_turn("s", [UserText("go")], [SPEC])

    history = [
        UserText("go"),
        first,
        ToolResult("fc_1", "get_trades", {"trades": []}),
        ToolResult("fc_2", "get_trades", {"error": "account acc_x does not exist"}, is_error=True),
    ]
    await gemini.next_turn("s", history, [SPEC])

    sent = sdk.requests[1]["input"]
    # The model's own steps go back exactly as received, thought signature included.
    assert sent[1:3] == first.raw
    assert sent[3] == {
        "type": "function_result",
        "name": "get_trades",
        "call_id": "fc_1",
        "result": [{"type": "text", "text": json.dumps({"trades": []})}],
    }
    assert sent[4]["is_error"] is True
    assert sdk.requests[1]["tools"] == sdk.requests[0]["tools"]


async def test_a_reply_without_a_call_is_text() -> None:
    gemini, _ = client(interaction(steps=[text("I need more data.")]))

    turn = await gemini.next_turn("s", [UserText("go")], [SPEC])

    assert turn == ModelTurn(text="I need more data.", raw=[text("I need more data.")])


async def test_a_failed_interaction_is_an_error() -> None:
    gemini, _ = client(interaction(status="failed", steps=[]))

    with pytest.raises(LLMError, match="failed"):
        await gemini.next_turn("s", [UserText("go")], [SPEC])


def response(status: int) -> httpx.Response:
    return httpx.Response(status, text="{}", request=httpx.Request("POST", "https://example.test"))


@pytest.mark.parametrize(
    "error",
    [
        GenAiError("Resource exhausted", response(429)),
        public_errors.ClientError(429, {"error": {"message": "quota"}}),
    ],
)
async def test_a_429_is_rate_limited(error: Exception) -> None:
    gemini, _ = client(error)

    with pytest.raises(RateLimited):
        await gemini.next_turn("s", [UserText("go")], [SPEC])


@pytest.mark.parametrize(
    "error",
    [
        # What Google answers to a made-up key (seen 13 Dec 2026).
        public_errors.ClientError(
            400, {"error": {"message": "API key not valid. Please pass a valid API key."}}
        ),
        GenAiError("Permission denied", response(403)),
        GenAiError("Unauthenticated", response(401)),
    ],
)
async def test_a_key_the_provider_does_not_accept_is_told_apart(error: Exception) -> None:
    gemini, _ = client(error)

    with pytest.raises(KeyRejected):
        await gemini.next_turn("s", [UserText("go")], [SPEC])


async def test_a_bad_request_that_is_not_about_the_key_is_an_ordinary_error() -> None:
    gemini, _ = client(public_errors.ClientError(400, {"error": {"message": "bad schema"}}))

    with pytest.raises(LLMError) as raised:
        await gemini.next_turn("s", [UserText("go")], [SPEC])
    assert not isinstance(raised.value, KeyRejected)


@pytest.mark.parametrize(
    "error",
    [
        GenAiError("Internal", response(500)),
        httpx.ReadTimeout("timed out"),
    ],
)
async def test_other_failures_are_errors(error: Exception) -> None:
    gemini, _ = client(error)

    with pytest.raises(LLMError) as raised:
        await gemini.next_turn("s", [UserText("go")], [SPEC])
    assert not isinstance(raised.value, RateLimited)


def test_the_sdk_is_built_without_retries_and_with_a_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: dict[str, Any] = {}

    def fake_client(**kwargs: Any) -> Any:
        built.update(kwargs)
        return SimpleNamespace(aio=SimpleNamespace(interactions=None))

    monkeypatch.setattr("google.genai.Client", fake_client)

    GeminiClient("key-from-env", "gemini-4-hydrogen", timeout_s=25)

    assert built["api_key"] == "key-from-env"
    options = built["http_options"]
    # The SDK retries 429s by default, which would spend free-tier quota and delay the answer.
    assert options.retry_options.attempts == 1
    assert options.timeout == 25_000
