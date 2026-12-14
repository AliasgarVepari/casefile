"""The Claude client, against a stand-in for the SDK. No request leaves the machine.

Responses are built with the SDK's own types, so a renamed field shows up here. Request shapes
follow Anthropic's Python SDK guide for tool use, read on 14 Dec 2026.
"""

import json
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2 as httpx
import pytest
from anthropic.types import Message

from app.agent.llm.base import (
    KeyRejected,
    LLMError,
    ModelTurn,
    RateLimited,
    ToolResult,
    UserText,
)
from app.agent.llm.claude import ClaudeClient, ClaudeKeys
from tests.test_gemini_client import SPEC

pytestmark = pytest.mark.anyio

MODEL = "claude-opus-5-5"
THINKING = {"type": "thinking", "thinking": "", "signature": "sig_abc"}
TOOL_USE = {
    "type": "tool_use",
    "id": "toolu_1",
    "name": "get_trades",
    "input": {"account_id": "acc_a"},
}


def message(*content: dict[str, Any], stop_reason: str = "tool_use", **values: Any) -> Message:
    return Message.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": MODEL,
            "content": list(content),
            "stop_reason": stop_reason,
            "usage": {"input_tokens": 1200, "output_tokens": 100},
            **values,
        }
    )


def status_error(kind: type[anthropic.APIStatusError], status: int, text: str = "no") -> Exception:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return kind(text, response=httpx.Response(status, request=request), body=None)


class FakeMessages:
    def __init__(self, *responses: Message | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Message:
        self.requests.append(kwargs)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def client(*responses: Message | Exception) -> tuple[ClaudeClient, FakeMessages]:
    messages = FakeMessages(*responses)
    return ClaudeClient("unused", MODEL, client=SimpleNamespace(messages=messages)), messages


async def test_a_tool_use_block_becomes_a_tool_call() -> None:
    claude, _ = client(message(THINKING, TOOL_USE))

    turn = await claude.next_turn("system", [UserText("go")], [SPEC])

    (call,) = turn.tool_calls
    assert (call.call_id, call.name) == ("toolu_1", "get_trades")
    assert call.arguments == {"account_id": "acc_a"}
    # Thinking is billed as output and already counted in it.
    assert (turn.input_tokens, turn.output_tokens) == (1200, 100)
    assert turn.raw == [THINKING, TOOL_USE]
    json.dumps(turn.raw)  # a recording stores it


async def test_the_request_carries_system_prompt_tools_and_adaptive_thinking() -> None:
    claude, sdk = client(message(TOOL_USE))

    await claude.next_turn("You investigate fraud.", [UserText("go")], [SPEC])

    (request,) = sdk.requests
    assert request["model"] == MODEL
    assert request["system"] == "You investigate fraud."
    assert request["tools"] == [
        {
            "name": "get_trades",
            "description": "An account's trades.",
            "input_schema": SPEC.parameters,
        }
    ]
    assert request["messages"] == [{"role": "user", "content": [{"type": "text", "text": "go"}]}]
    # Claude Opus 5.5 rejects a thinking budget and a forced tool call.
    assert request["thinking"] == {"type": "adaptive"}
    assert request["output_config"] == {"effort": "medium"}
    assert "tool_choice" not in request


async def test_a_turns_results_go_back_in_one_user_message_after_its_own_blocks() -> None:
    second = dict(TOOL_USE, id="toolu_2")
    claude, sdk = client(message(THINKING, TOOL_USE, second), message(stop_reason="end_turn"))
    first = await claude.next_turn("s", [UserText("go")], [SPEC])

    history = [
        UserText("go"),
        first,
        ToolResult("toolu_1", "get_trades", {"trades": []}),
        ToolResult("toolu_2", "get_trades", {"error": "no such account"}, is_error=True),
    ]
    await claude.next_turn("s", history, [SPEC])

    sent = sdk.requests[1]["messages"]
    assert [m["role"] for m in sent] == ["user", "assistant", "user"]
    # The model's own blocks go back exactly as received, thinking signature included.
    assert sent[1]["content"] == [THINKING, TOOL_USE, second]
    assert sent[2]["content"] == [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": '{"trades": []}'},
        {
            "type": "tool_result",
            "tool_use_id": "toolu_2",
            "content": '{"error": "no such account"}',
            "is_error": True,
        },
    ]


async def test_a_reply_without_a_tool_call_is_text_and_a_reminder_follows_it() -> None:
    said = {"type": "text", "text": "I think it is fraud."}
    claude, sdk = client(message(said, stop_reason="end_turn"), message(TOOL_USE))
    first = await claude.next_turn("s", [UserText("go")], [SPEC])

    await claude.next_turn("s", [UserText("go"), first, UserText("submit it")], [SPEC])

    assert first.text == "I think it is fraud." and first.tool_calls == []
    assert sdk.requests[1]["messages"][1:] == [
        {"role": "assistant", "content": [said]},
        {"role": "user", "content": [{"type": "text", "text": "submit it"}]},
    ]


async def test_an_empty_reply_is_not_sent_back_as_an_empty_message() -> None:
    claude, sdk = client(message(TOOL_USE))

    await claude.next_turn("s", [UserText("go"), ModelTurn(), UserText("submit it")], [SPEC])

    assert sdk.requests[0]["messages"] == [
        {
            "role": "user",
            "content": [{"type": "text", "text": "go"}, {"type": "text", "text": "submit it"}],
        }
    ]


async def test_a_refusal_ends_the_investigation() -> None:
    declined = message(
        stop_reason="refusal",
        stop_details={"type": "refusal", "category": "cyber", "explanation": None},
    )
    claude, _ = client(declined)

    with pytest.raises(LLMError, match="declined the request \\(cyber\\)"):
        await claude.next_turn("s", [UserText("go")], [SPEC])


async def test_a_reply_cut_off_at_the_token_limit_is_an_error() -> None:
    claude, _ = client(message(TOOL_USE, stop_reason="max_tokens"))

    with pytest.raises(LLMError, match="cut off"):
        await claude.next_turn("s", [UserText("go")], [SPEC])


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (status_error(anthropic.RateLimitError, 429), RateLimited),
        (status_error(anthropic.AuthenticationError, 401), KeyRejected),
        (status_error(anthropic.PermissionDeniedError, 403), KeyRejected),
        # No credit left: the key's owner can fix it, as with a spent quota.
        (status_error(anthropic.APIStatusError, 402), RateLimited),
        (status_error(anthropic.InternalServerError, 500), LLMError),
        (anthropic.APITimeoutError(httpx.Request("POST", "https://api.anthropic.com")), LLMError),
    ],
)
async def test_provider_errors_become_ours(error: Exception, expected: type[LLMError]) -> None:
    claude, _ = client(error)

    with pytest.raises(LLMError) as raised:
        await claude.next_turn("s", [UserText("go")], [SPEC])

    assert type(raised.value) is expected


async def test_a_rejected_key_error_does_not_repeat_what_the_provider_said() -> None:
    claude, _ = client(status_error(anthropic.AuthenticationError, 401, "bad key sk-ant-secret"))

    with pytest.raises(KeyRejected) as raised:
        await claude.next_turn("s", [UserText("go")], [SPEC])

    assert str(raised.value) == "Claude rejected the API key (HTTP 401)"


class Lookup(ClaudeKeys):
    """The key check, with the provider's answer decided here."""

    def __init__(self, answer: Exception | None) -> None:
        super().__init__(MODEL)
        self.answer = answer
        self.asked: list[str] = []

    async def _look_up(self, key: str) -> Any:
        self.asked.append(key)
        if self.answer is not None:
            raise self.answer


async def test_a_key_the_provider_accepts_passes_the_check() -> None:
    keys = Lookup(None)

    await keys.check("sk-ant-good")

    assert keys.asked == ["sk-ant-good"]
    assert keys.client("sk-ant-good").model == MODEL


@pytest.mark.parametrize(
    ("answer", "expected", "says"),
    [
        (
            status_error(anthropic.AuthenticationError, 401, "bad key sk-ant-secret"),
            KeyRejected,
            "Anthropic rejected the API key (HTTP 401)",
        ),
        (
            status_error(anthropic.NotFoundError, 404, "sk-ant-secret"),
            LLMError,
            f"this key cannot use the model {MODEL}",
        ),
        (
            status_error(anthropic.InternalServerError, 500, "sk-ant-secret"),
            LLMError,
            "could not check the key with Anthropic (HTTP 500)",
        ),
        (
            anthropic.APITimeoutError(httpx.Request("GET", "https://api.anthropic.com")),
            LLMError,
            "could not check the key with Anthropic (APITimeoutError)",
        ),
    ],
)
async def test_a_failed_check_says_why_without_the_providers_words(
    answer: Exception, expected: type[LLMError], says: str
) -> None:
    with pytest.raises(LLMError) as raised:
        await Lookup(answer).check("sk-ant-secret")

    assert type(raised.value) is expected
    assert str(raised.value) == says
    # Nothing of the original error travels with ours: it may carry the key.
    assert raised.value.__cause__ is None and raised.value.__suppress_context__
