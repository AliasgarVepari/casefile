"""The DeepSeek client, against a stand-in for the SDK. No request leaves the machine.

Responses are built with the `openai` SDK's own types, which is how DeepSeek's guides call the
API. Request shapes follow https://api-docs.deepseek.com/guides/thinking_mode (tool calls in
thinking mode), read on 14 Dec 2026.
"""

from types import SimpleNamespace
from typing import Any

import httpx2 as httpx
import openai
import pytest
from openai.types.chat import ChatCompletion

from app.agent.llm.base import KeyRejected, LLMError, RateLimited, ToolResult, UserText
from app.agent.llm.deepseek import DeepSeekClient, DeepSeekKeys
from tests.test_gemini_client import SPEC

pytestmark = pytest.mark.anyio

MODEL = "deepseek-flash"
TOOL_CALL = {
    "id": "call_00_a",
    "type": "function",
    "function": {"name": "get_trades", "arguments": '{"account_id": "acc_a"}'},
}
CALLING = {
    "role": "assistant",
    "content": "",
    "reasoning_content": "I need the trades first.",
    "tool_calls": [TOOL_CALL],
}


def completion(message: dict[str, Any], finish_reason: str = "tool_calls") -> ChatCompletion:
    return ChatCompletion.model_validate(
        {
            "id": "cmpl_1",
            "object": "chat.completion",
            "created": 0,
            "model": MODEL,
            "choices": [{"index": 0, "finish_reason": finish_reason, "message": message}],
            "usage": {
                "prompt_tokens": 1200,
                "completion_tokens": 100,
                "total_tokens": 1300,
                "completion_tokens_details": {"reasoning_tokens": 70},
            },
        }
    )


def status_error(kind: type[openai.APIStatusError], status: int, text: str = "no") -> Exception:
    request = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
    return kind(text, response=httpx.Response(status, request=request), body=None)


class FakeCompletions:
    def __init__(self, *responses: ChatCompletion | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> ChatCompletion:
        self.requests.append(kwargs)
        answer = self.responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def client(*responses: ChatCompletion | Exception) -> tuple[DeepSeekClient, FakeCompletions]:
    fake = FakeCompletions(*responses)
    sdk = SimpleNamespace(chat=SimpleNamespace(completions=fake))
    return DeepSeekClient("unused", MODEL, client=sdk), fake


async def test_a_tool_call_becomes_ours_and_the_reasoning_is_kept_to_send_back() -> None:
    deepseek, _ = client(completion(CALLING))

    turn = await deepseek.next_turn("system", [UserText("go")], [SPEC])

    (call,) = turn.tool_calls
    assert (call.call_id, call.name) == ("call_00_a", "get_trades")
    assert call.arguments == {"account_id": "acc_a"}
    # Reasoning is billed as output and already counted in it.
    assert (turn.input_tokens, turn.output_tokens) == (1200, 100)
    assert turn.raw == [CALLING]


async def test_the_request_carries_system_prompt_and_tools() -> None:
    deepseek, sdk = client(completion(CALLING))

    await deepseek.next_turn("You investigate fraud.", [UserText("go")], [SPEC])

    (request,) = sdk.requests
    assert request["model"] == MODEL
    assert request["messages"] == [
        {"role": "system", "content": "You investigate fraud."},
        {"role": "user", "content": "go"},
    ]
    assert request["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "get_trades",
                "description": "An account's trades.",
                "parameters": SPEC.parameters,
            },
        }
    ]


async def test_every_earlier_turn_goes_back_with_its_reasoning() -> None:
    talking = {"role": "assistant", "content": "It is fraud.", "reasoning_content": "Clear."}
    deepseek, sdk = client(completion(CALLING), completion(talking, "stop"), completion(CALLING))
    first = await deepseek.next_turn("s", [UserText("go")], [SPEC])
    result = ToolResult("call_00_a", "get_trades", {"trades": []})
    second = await deepseek.next_turn("s", [UserText("go"), first, result], [SPEC])

    history = [UserText("go"), first, result, second, UserText("submit it")]
    await deepseek.next_turn("s", history, [SPEC])

    assert second.text == "It is fraud." and second.tool_calls == []
    # Without the reasoning of each earlier turn, tool-less ones included, the API answers 400.
    assert sdk.requests[2]["messages"][2:] == [
        CALLING,
        {"role": "tool", "tool_call_id": "call_00_a", "content": '{"trades": []}'},
        talking,
        {"role": "user", "content": "submit it"},
    ]


async def test_a_reply_that_stopped_early_is_an_error() -> None:
    deepseek, _ = client(completion({"role": "assistant", "content": "It is"}, "length"))

    with pytest.raises(LLMError, match="stopped early \\(length\\)"):
        await deepseek.next_turn("s", [UserText("go")], [SPEC])


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (status_error(openai.RateLimitError, 429), RateLimited),
        (status_error(openai.AuthenticationError, 401), KeyRejected),
        # "Insufficient balance": the key's owner can fix it, as with a spent quota.
        (status_error(openai.APIStatusError, 402), RateLimited),
        (status_error(openai.InternalServerError, 500), LLMError),
    ],
)
async def test_provider_errors_become_ours(error: Exception, expected: type[LLMError]) -> None:
    deepseek, _ = client(error)

    with pytest.raises(LLMError) as raised:
        await deepseek.next_turn("s", [UserText("go")], [SPEC])

    assert type(raised.value) is expected


async def test_the_key_check_names_the_provider_and_not_the_key() -> None:
    class Lookup(DeepSeekKeys):
        async def _look_up(self, key: str) -> Any:
            raise status_error(openai.AuthenticationError, 401, f"Authentication Fails: {key}")

    with pytest.raises(KeyRejected) as raised:
        await Lookup(MODEL).check("sk-secret")

    assert str(raised.value) == "DeepSeek rejected the API key (HTTP 401)"
