"""Anthropic's Claude through the official SDK (`anthropic`), Messages API.

The whole conversation is sent on every request. The model's own content blocks, thinking
blocks included, go back exactly as received and in the same place: Claude Opus 5.5 ties its
thinking to the conversation that produced it, so history is only ever appended to.

Request shape follows Anthropic's Python SDK guide for tool use (manual loop), read on
14 Dec 2026. Three things there decide the code below:
- Thinking is adaptive and cannot be switched off on Claude Opus 5.5; depth is set by effort.
- Forcing a tool call (`tool_choice`) is a 400 on that model, so the prompt asks for the
  submission and the loop nudges a turn that calls nothing.
- All the results of one turn's tool calls go back in a single user message.

A refusal (`stop_reason: "refusal"`) ends the investigation for a human to pick up. Anthropic
can re-run a refused request on another model (`fallbacks`); that is not used here, because
the case file would then name a model that did not write it.
"""

import json
from typing import Any, Literal

from app.agent.llm.base import (
    Item,
    LLMClient,
    LLMError,
    ModelTurn,
    ToolCall,
    ToolSpec,
    UserText,
)
from app.agent.llm.sdk import SdkKeys, failure

WHO = "Claude"
# Room for the thinking and the case file in one reply; small enough not to need streaming.
MAX_TOKENS = 16000
# Claude Opus 5.5's own default, set so that a change of default cannot change the cost.
EFFORT = "medium"


def _tool(spec: ToolSpec) -> dict[str, Any]:
    return {"name": spec.name, "description": spec.description, "input_schema": spec.parameters}


def _messages(history: list[Item]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for item in history:
        if isinstance(item, ModelTurn):
            if item.raw:  # an empty assistant message is not accepted
                messages.append({"role": "assistant", "content": list(item.raw)})
            continue
        block: dict[str, Any]
        if isinstance(item, UserText):
            block = {"type": "text", "text": item.text}
        else:
            block = {
                "type": "tool_result",
                "tool_use_id": item.call_id,
                "content": json.dumps(item.content),
            }
            if item.is_error:
                block["is_error"] = True
        if messages and messages[-1]["role"] == "user":
            messages[-1]["content"].append(block)
        else:
            messages.append({"role": "user", "content": [block]})
    return messages


def _sdk_client(sdk: Any, key: str, timeout_s: float) -> Any:
    return sdk.AsyncAnthropic(api_key=key, timeout=timeout_s, max_retries=0)


class ClaudeClient:
    mode: Literal["live", "recorded", "scripted"] = "live"

    def __init__(
        self, api_key: str, model: str, *, timeout_s: float = 30.0, client: Any = None
    ) -> None:
        import anthropic

        self.model = model
        self._sdk = anthropic
        self._messages = (client or _sdk_client(anthropic, api_key, timeout_s)).messages

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        try:
            message = await self._messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=_messages(history),
                tools=[_tool(spec) for spec in tools],
                thinking={"type": "adaptive"},
                output_config={"effort": EFFORT},
            )
        except Exception as error:
            raise failure(self._sdk, error, WHO) from error

        # A refusal arrives as an ordinary reply, possibly with no content at all.
        if message.stop_reason == "refusal":
            category = getattr(message.stop_details, "category", None)
            raise LLMError(f"{WHO} declined the request ({category or 'no category given'})")
        if message.stop_reason == "max_tokens":
            raise LLMError(f"{WHO}'s reply was cut off at {MAX_TOKENS} tokens")
        usage = message.usage
        return ModelTurn(
            text="".join(block.text for block in message.content if block.type == "text"),
            tool_calls=[
                ToolCall(block.id, block.name, dict(block.input))
                for block in message.content
                if block.type == "tool_use"
            ],
            # Everything read, cached or not (nothing is cached here). Thinking is in the output.
            input_tokens=usage.input_tokens
            + (usage.cache_creation_input_tokens or 0)
            + (usage.cache_read_input_tokens or 0),
            output_tokens=usage.output_tokens,
            raw=[block.to_dict(mode="json") for block in message.content],
        )


class ClaudeKeys(SdkKeys):
    label = "Anthropic"

    def _sdk(self) -> Any:
        import anthropic

        return anthropic

    def _client(self, key: str) -> LLMClient:
        return ClaudeClient(key, self.model, timeout_s=self._timeout_s)

    async def _look_up(self, key: str) -> Any:
        client = _sdk_client(self._sdk(), key, self._check_timeout_s)
        return await client.models.retrieve(self.model)
