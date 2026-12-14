"""OpenAI through the official SDK (`openai`), Responses API.

Stateless (`store=False`): the whole conversation is sent on every request and nothing is
kept on OpenAI's side. The model's own output items, encrypted reasoning included, go back
exactly as received and in the same place, as the guides require: a changed history makes
the API drop the reasoning.
https://developers.openai.com/api/docs/guides/function-calling and .../guides/reasoning
("Preserve reasoning without stored responses"), read on 14 Dec 2026.

`strict` is switched off on every tool. Left out, the API rewrites each schema into strict
mode, where every argument is required; our tools have optional arguments and check what
they are given themselves.
"""

import json
from typing import Any, Literal

from app.agent.llm.base import (
    Item,
    LLMClient,
    LLMError,
    ModelTurn,
    ToolCall,
    ToolResult,
    ToolSpec,
    UserText,
)
from app.agent.llm.sdk import SdkKeys, failure

WHO = "OpenAI"


def _tool(spec: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "name": spec.name,
        "description": spec.description,
        "parameters": spec.parameters,
        "strict": False,
    }


def _entries(item: Item) -> list[dict[str, Any]]:
    if isinstance(item, UserText):
        return [{"role": "user", "content": item.text}]
    if isinstance(item, ToolResult):
        # No error flag in this API: the content itself says what went wrong.
        return [
            {
                "type": "function_call_output",
                "call_id": item.call_id,
                "output": json.dumps(item.content),
            }
        ]
    return list(item.raw)


def arguments_of(text: str | None, who: str) -> dict[str, Any]:
    """A tool call's arguments, which these APIs send as a JSON string."""
    try:
        arguments = json.loads(text or "{}")
    except ValueError:
        arguments = None
    if not isinstance(arguments, dict):
        raise LLMError(f"{who} sent tool arguments that are not a JSON object")
    return arguments


def sdk_client(sdk: Any, key: str, timeout_s: float, base_url: str | None = None) -> Any:
    return sdk.AsyncOpenAI(api_key=key, base_url=base_url, timeout=timeout_s, max_retries=0)


class OpenAIClient:
    mode: Literal["live", "recorded", "scripted"] = "live"

    def __init__(
        self, api_key: str, model: str, *, timeout_s: float = 30.0, client: Any = None
    ) -> None:
        import openai

        self.model = model
        self._sdk = openai
        self._responses = (client or sdk_client(openai, api_key, timeout_s)).responses

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        try:
            response = await self._responses.create(
                model=self.model,
                store=False,
                instructions=system,
                input=[entry for item in history for entry in _entries(item)],
                tools=[_tool(spec) for spec in tools],
            )
        except Exception as error:
            raise failure(self._sdk, error, WHO) from error

        if response.status != "completed":
            why = getattr(response.incomplete_details, "reason", None) or response.error
            raise LLMError(f"{WHO} response {response.status}: {why}")
        for item in response.output:
            if item.type == "message" and any(part.type == "refusal" for part in item.content):
                raise LLMError(f"{WHO} declined the request")
        usage = response.usage
        return ModelTurn(
            text=response.output_text or "",
            tool_calls=[
                ToolCall(item.call_id, item.name, arguments_of(item.arguments, WHO))
                for item in response.output
                if item.type == "function_call"
            ],
            input_tokens=usage.input_tokens if usage is not None else None,
            # Reasoning tokens are billed as output and already counted in it.
            output_tokens=usage.output_tokens if usage is not None else None,
            raw=[item.to_dict(mode="json") for item in response.output],
        )


class OpenAIKeys(SdkKeys):
    label = "OpenAI"

    def _sdk(self) -> Any:
        import openai

        return openai

    def _client(self, key: str) -> LLMClient:
        return OpenAIClient(key, self.model, timeout_s=self._timeout_s)

    async def _look_up(self, key: str) -> Any:
        client = sdk_client(self._sdk(), key, self._check_timeout_s)
        return await client.models.retrieve(self.model)
