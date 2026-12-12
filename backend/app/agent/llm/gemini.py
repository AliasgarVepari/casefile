"""Google Gemini through the official SDK (google-genai).

Uses the Interactions API in stateless mode (`store=False`): the whole conversation is sent on
every request and nothing is kept on Google's side. The model's own steps, including thought
signatures, are sent back exactly as received, as the docs require.
https://ai.google.dev/gemini-api/docs/function-calling, read on 12 Dec 2026.

The SDK retries 429s on its own by default. That is switched off: a 429 means a quota is spent
(the day's requests on the free tier, the minute's requests or spend on the paid one), and
retrying would only keep the investigation waiting.
"""

import json
from typing import Any, Literal

from app.agent.llm.base import (
    Item,
    LLMError,
    ModelTurn,
    RateLimited,
    ToolCall,
    ToolResult,
    ToolSpec,
    UserText,
)


def _status_code(error: Exception) -> int | None:
    # The Interactions API raises GenAiError (status_code); the rest of the SDK, APIError (code).
    for name in ("status_code", "code"):
        value = getattr(error, name, None)
        if isinstance(value, int):
            return value
    return None


def _step(item: Item) -> list[dict[str, Any]]:
    if isinstance(item, UserText):
        return [{"type": "user_input", "content": [{"type": "text", "text": item.text}]}]
    if isinstance(item, ToolResult):
        step: dict[str, Any] = {
            "type": "function_result",
            "name": item.name,
            "call_id": item.call_id,
            "result": [{"type": "text", "text": json.dumps(item.content)}],
        }
        if item.is_error:
            step["is_error"] = True
        return [step]
    return list(item.raw)


def _declaration(spec: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "name": spec.name,
        "description": spec.description,
        "parameters": spec.parameters,
    }


class GeminiClient:
    mode: Literal["live", "recorded", "scripted"] = "live"

    def __init__(
        self, api_key: str, model: str, *, timeout_s: float = 30.0, client: Any = None
    ) -> None:
        self.model = model
        if client is None:
            from google import genai
            from google.genai import types

            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(
                    timeout=int(timeout_s * 1000),
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
        self._interactions = client.aio.interactions

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        try:
            interaction = await self._interactions.create(
                model=self.model,
                store=False,
                system_instruction=system,
                input=[step for item in history for step in _step(item)],
                tools=[_declaration(spec) for spec in tools],
            )
        except Exception as error:
            status = _status_code(error)
            if status == 429:
                raise RateLimited(f"Gemini refused with 429: {error}") from error
            detail = f"HTTP {status}" if status else type(error).__name__
            raise LLMError(f"Gemini request failed ({detail}): {error}") from error

        if interaction.status in ("failed", "cancelled"):
            raise LLMError(f"Gemini interaction {interaction.status}: {interaction.errors}")
        steps = list(interaction.steps or [])
        calls = [
            ToolCall(step.id, step.name, dict(step.arguments or {}))
            for step in steps
            if step.type == "function_call"
        ]
        usage = interaction.usage
        output_tokens = None
        if usage is not None and usage.total_output_tokens is not None:
            output_tokens = usage.total_output_tokens + (usage.total_thought_tokens or 0)
        return ModelTurn(
            text=interaction.output_text or "",
            tool_calls=calls,
            input_tokens=usage.total_input_tokens if usage is not None else None,
            output_tokens=output_tokens,
            raw=[step.model_dump() for step in steps],
        )
