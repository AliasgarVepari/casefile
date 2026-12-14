"""DeepSeek through the `openai` SDK pointed at DeepSeek's address, Chat Completions format:
the way DeepSeek's own guides call it.

Thinking mode is on by default. With tools in the request, every earlier assistant message
must go back with its `reasoning_content`, or the API answers 400; so each turn is kept as
the message DeepSeek's guide says to send back (role, content, reasoning_content, tool_calls).
https://api-docs.deepseek.com/guides/thinking_mode and .../guides/tool_calls, read on
14 Dec 2026.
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
from app.agent.llm.openai_responses import arguments_of, sdk_client
from app.agent.llm.sdk import SdkKeys, failure

WHO = "DeepSeek"
BASE_URL = "https://api.deepseek.com"


def _tool(spec: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.description,
            "parameters": spec.parameters,
        },
    }


def _messages(item: Item) -> list[dict[str, Any]]:
    if isinstance(item, UserText):
        return [{"role": "user", "content": item.text}]
    if isinstance(item, ToolResult):
        return [{"role": "tool", "tool_call_id": item.call_id, "content": json.dumps(item.content)}]
    return list(item.raw)


def _kept(message: Any) -> dict[str, Any]:
    """The assistant message to send back on later requests."""
    kept: dict[str, Any] = {"role": "assistant", "content": message.content}
    reasoning = getattr(message, "reasoning_content", None)
    if reasoning is not None:
        kept["reasoning_content"] = reasoning
    if message.tool_calls:
        kept["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.function.name, "arguments": call.function.arguments},
            }
            for call in message.tool_calls
        ]
    return kept


class DeepSeekClient:
    mode: Literal["live", "recorded", "scripted"] = "live"

    def __init__(
        self, api_key: str, model: str, *, timeout_s: float = 30.0, client: Any = None
    ) -> None:
        import openai

        self.model = model
        self._sdk = openai
        client = client or sdk_client(openai, api_key, timeout_s, BASE_URL)
        self._completions = client.chat.completions

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        try:
            completion = await self._completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    *(message for item in history for message in _messages(item)),
                ],
                tools=[_tool(spec) for spec in tools],
            )
        except Exception as error:
            raise failure(self._sdk, error, WHO) from error

        choice = completion.choices[0]
        if choice.finish_reason not in ("stop", "tool_calls"):
            raise LLMError(f"{WHO} stopped early ({choice.finish_reason})")
        message = choice.message
        usage = completion.usage
        return ModelTurn(
            text=message.content or "",
            tool_calls=[
                ToolCall(call.id, call.function.name, arguments_of(call.function.arguments, WHO))
                for call in message.tool_calls or []
            ],
            input_tokens=usage.prompt_tokens if usage is not None else None,
            # Reasoning tokens are billed as output and already counted in it.
            output_tokens=usage.completion_tokens if usage is not None else None,
            raw=[_kept(message)],
        )


class DeepSeekKeys(SdkKeys):
    label = "DeepSeek"

    def _sdk(self) -> Any:
        import openai

        return openai

    def _client(self, key: str) -> LLMClient:
        return DeepSeekClient(key, self.model, timeout_s=self._timeout_s)

    async def _look_up(self, key: str) -> Any:
        client = sdk_client(self._sdk(), key, self._check_timeout_s, BASE_URL)
        # DeepSeek lists its models; it has no lookup of one.
        return await client.models.list()
