"""A deterministic stand-in for a model. Every automated test uses it; none calls a provider."""

import copy
import itertools
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal

from app.agent.llm.base import Item, LLMError, ModelTurn, ToolCall, ToolSpec

_call_ids = itertools.count(1)


def call(name: str, **arguments: Any) -> ModelTurn:
    """A model turn that calls one tool."""
    return calls((name, arguments))


def calls(*requests: tuple[str, dict[str, Any]]) -> ModelTurn:
    """A model turn that calls several tools at once."""
    return ModelTurn(
        tool_calls=[
            ToolCall(f"call_{next(_call_ids)}", name, arguments) for name, arguments in requests
        ],
        input_tokens=100,
        output_tokens=20,
    )


def say(text: str) -> ModelTurn:
    """A model turn with text and no tool call."""
    return ModelTurn(text=text, input_tokens=100, output_tokens=20)


@dataclass(frozen=True)
class Request:
    system: str
    history: list[Item]
    tools: list[ToolSpec]


Policy = Callable[[Request], ModelTurn]


class ScriptedLLM:
    """Plays a fixed list of turns, or asks a policy for each turn given the conversation."""

    mode: Literal["live", "recorded", "scripted"] = "scripted"

    def __init__(
        self, script: Iterable[ModelTurn] | Policy, *, model: str = "scripted-model"
    ) -> None:
        self.model = model
        self._policy = script if callable(script) else None
        self._turns = [] if callable(script) else list(script)
        self.requests: list[Request] = []

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        # A copy, so later changes to the conversation do not rewrite what was sent.
        request = Request(system, copy.deepcopy(history), list(tools))
        self.requests.append(request)
        if self._policy is not None:
            return self._policy(request)
        if not self._turns:
            raise LLMError("the scripted model has no turns left")
        return self._turns.pop(0)
