"""The OpenAI client, against a stand-in for the SDK. No request leaves the machine.

Responses are built with the SDK's own types, so a renamed field shows up here. Request shapes
follow https://developers.openai.com/api/docs/guides/function-calling (Responses API) and the
reasoning guide's stateless mode, read on 14 Dec 2026.
"""

import json
from types import SimpleNamespace
from typing import Any

import httpx2 as httpx
import openai
import pytest
from openai.types.responses import Response

from app.agent.llm.base import KeyRejected, LLMError, RateLimited, ToolResult, UserText
from app.agent.llm.openai_responses import OpenAIClient, OpenAIKeys
from tests.test_gemini_client import SPEC

pytestmark = pytest.mark.anyio

MODEL = "gpt-6.2-sol"
REASONING = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "gAAAA"}
FUNCTION_CALL = {
    "type": "function_call",
    "id": "fc_1",
    "call_id": "call_1",
    "name": "get_trades",
    "arguments": '{"account_id": "acc_a"}',
    "status": "completed",
}


def said(part: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "message",
        "id": "msg_1",
        "role": "assistant",
        "status": "completed",
        "content": [part],
    }


def response(*output: dict[str, Any], status: str = "completed", **values: Any) -> Response:
    return Response.model_validate(
        {
            "id": "resp_1",
            "object": "response",
            "created_at": 0,
            "model": MODEL,
            "status": status,
            "output": list(output),
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
            "usage": {
                "input_tokens": 1200,
                "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                "output_tokens": 100,
                "output_tokens_details": {"reasoning_tokens": 70},
                "total_tokens": 1300,
            },
            **values,
        }
    )


def status_error(kind: type[openai.APIStatusError], status: int, text: str = "no") -> Exception:
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    return kind(text, response=httpx.Response(status, request=request), body=None)


class FakeResponses:
    def __init__(self, *responses: Response | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Response:
        self.requests.append(kwargs)
        answer = self.responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def client(*responses: Response | Exception) -> tuple[OpenAIClient, FakeResponses]:
    fake = FakeResponses(*responses)
    return OpenAIClient("unused", MODEL, client=SimpleNamespace(responses=fake)), fake


async def test_a_function_call_becomes_a_tool_call() -> None:
    gpt, _ = client(response(REASONING, FUNCTION_CALL))

    turn = await gpt.next_turn("system", [UserText("go")], [SPEC])

    (call,) = turn.tool_calls
    # Results are matched by `call_id`, not by the item's own `id`.
    assert (call.call_id, call.name) == ("call_1", "get_trades")
    assert call.arguments == {"account_id": "acc_a"}
    # Reasoning is billed as output and already counted in it.
    assert (turn.input_tokens, turn.output_tokens) == (1200, 100)
    assert turn.raw == [REASONING, FUNCTION_CALL]
    json.dumps(turn.raw)  # a recording stores it


async def test_the_request_is_stateless_and_carries_system_prompt_and_tools() -> None:
    gpt, sdk = client(response(FUNCTION_CALL))

    await gpt.next_turn("You investigate fraud.", [UserText("go")], [SPEC])

    (request,) = sdk.requests
    assert request["model"] == MODEL
    # Nothing is kept on the provider's side; the whole conversation is sent each time.
    assert request["store"] is False
    assert request["instructions"] == "You investigate fraud."
    assert request["tools"] == [
        {
            "type": "function",
            "name": "get_trades",
            "description": "An account's trades.",
            "parameters": SPEC.parameters,
            # Left out, the API would make every argument required.
            "strict": False,
        }
    ]
    assert request["input"] == [{"role": "user", "content": "go"}]


async def test_earlier_output_and_tool_results_are_sent_back_in_order() -> None:
    gpt, sdk = client(
        response(REASONING, FUNCTION_CALL),
        response(said({"type": "output_text", "text": "ok", "annotations": []})),
    )
    first = await gpt.next_turn("s", [UserText("go")], [SPEC])

    history = [
        UserText("go"),
        first,
        ToolResult("call_1", "get_trades", {"error": "no such account"}, is_error=True),
    ]
    last = await gpt.next_turn("s", history, [SPEC])

    sent = sdk.requests[1]["input"]
    # The model's own items go back exactly as received, encrypted reasoning included.
    assert sent[1:3] == [REASONING, FUNCTION_CALL]
    assert sent[3] == {
        "type": "function_call_output",
        "call_id": "call_1",
        "output": '{"error": "no such account"}',
    }
    assert last.text == "ok" and last.tool_calls == []


async def test_an_unfinished_response_is_an_error() -> None:
    cut = response(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
    gpt, _ = client(cut)

    with pytest.raises(LLMError, match="incomplete: max_output_tokens"):
        await gpt.next_turn("s", [UserText("go")], [SPEC])


async def test_a_refusal_ends_the_investigation() -> None:
    gpt, _ = client(response(said({"type": "refusal", "refusal": "I cannot help with that."})))

    with pytest.raises(LLMError, match="declined"):
        await gpt.next_turn("s", [UserText("go")], [SPEC])


async def test_arguments_that_are_not_a_json_object_are_an_error() -> None:
    gpt, _ = client(response(dict(FUNCTION_CALL, arguments='{"account_id": ')))

    with pytest.raises(LLMError, match="not a JSON object"):
        await gpt.next_turn("s", [UserText("go")], [SPEC])


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        # Also what a key with no credit left gets (`insufficient_quota`).
        (status_error(openai.RateLimitError, 429), RateLimited),
        (status_error(openai.AuthenticationError, 401), KeyRejected),
        (status_error(openai.PermissionDeniedError, 403), KeyRejected),
        (status_error(openai.InternalServerError, 500), LLMError),
        (openai.APITimeoutError(httpx.Request("POST", "https://api.openai.com")), LLMError),
    ],
)
async def test_provider_errors_become_ours(error: Exception, expected: type[LLMError]) -> None:
    gpt, _ = client(error)

    with pytest.raises(LLMError) as raised:
        await gpt.next_turn("s", [UserText("go")], [SPEC])

    assert type(raised.value) is expected


async def test_a_rejected_key_error_does_not_repeat_what_the_provider_said() -> None:
    # OpenAI's own message quotes the start and end of the key.
    gpt, _ = client(status_error(openai.AuthenticationError, 401, "Incorrect API key: sk-ab*yz"))

    with pytest.raises(KeyRejected) as raised:
        await gpt.next_turn("s", [UserText("go")], [SPEC])

    assert str(raised.value) == "OpenAI rejected the API key (HTTP 401)"


async def test_the_key_check_names_the_provider_and_not_the_key() -> None:
    class Lookup(OpenAIKeys):
        async def _look_up(self, key: str) -> Any:
            raise status_error(openai.AuthenticationError, 401, f"Incorrect API key: {key}")

    with pytest.raises(KeyRejected) as raised:
        await Lookup(MODEL).check("sk-proj-secret")

    assert str(raised.value) == "OpenAI rejected the API key (HTTP 401)"
    assert raised.value.__cause__ is None and raised.value.__suppress_context__
