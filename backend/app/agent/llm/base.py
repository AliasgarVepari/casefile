"""The one interface every model client implements, whatever the provider.

A conversation is a list of items: the opening message, the model's turns and the results of
the tools it called. Text from the world (display names, payloads) only ever reaches the model
inside a `ToolResult`, never in the system prompt or a `UserText`.
"""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    # JSON schema of the arguments: an object with properties and required names.
    parameters: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class UserText:
    """Text written by this app: the opening brief or a reminder. Never data from the world."""

    text: str


@dataclass(frozen=True)
class ModelTurn:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int | None = None
    output_tokens: int | None = None
    # The provider's own record of the turn, sent back unchanged on the next request.
    raw: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    name: str
    content: dict[str, Any]
    is_error: bool = False


Item = UserText | ModelTurn | ToolResult


class LLMError(Exception):
    """The provider failed: the investigation stops and the case needs a human."""


class RateLimited(LLMError):
    """The provider refused for quota (HTTP 429) or for billing (HTTP 402). Not retried: the
    case ends rate limited."""


class KeyRejected(LLMError):
    """The provider does not accept the API key (invalid, revoked or not allowed this model)."""


class NotRecorded(LLMError):
    """A replayed investigation does not fit this case: no recording matches the flag, or the
    tools return something the recording never saw. The investigation is not finished; it can
    still be done live."""


class LLMClient(Protocol):
    # The model's name, shown with the case file.
    model: str
    # live: a real model now. recorded: a replay of a live run. scripted: the test fake.
    mode: Literal["live", "recorded", "scripted"]

    async def next_turn(
        self, system: str, history: list[Item], tools: list[ToolSpec]
    ) -> ModelTurn: ...
