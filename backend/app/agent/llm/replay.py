"""Replays investigations recorded with the live model ("recorded run" on the page).

Owner's decision (12 Dec 2026): replay mode plays a recorded scenario again exactly, with new
IDs, times, devices, addresses and instruments, and replays the investigation recorded with it.
This client is that second half. It never learns which scenario it is looking at: it finds a
recording by the flag it was given (rule, severity, and the reason with IDs and times taken
out), the way a human would recognise a case they had seen before.

Each turn it compares what the tools returned in this run with what they returned in the
recording. Wherever the two differ only by an ID, a time, a device, an address or an instrument,
it learns the correspondence; any other difference means this is not the recorded case, and it
raises `NotRecorded`. The recorded turn is then sent with everything translated: tool arguments,
and the case file's structured fields and its prose. The validator checks the result like any
other case file.

Market context is not compared: prices are never replayed, so a recorded remark about the
market may not match the ticks shown now. Past cases are compared: replays consult the
committed seed memory, which the recording consulted too, and an ID that is the same in both
(a past case's) stands for itself.
"""

import json
import re
import statistics
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict

from app.agent.llm.base import (
    Item,
    ModelTurn,
    NotRecorded,
    ToolCall,
    ToolResult,
    ToolSpec,
    UserText,
)

DIRECTORY = Path(__file__).resolve().parents[1] / "recordings"
# Tool results that differ from run to run, so they are neither compared nor learned from.
UNCOMPARED = frozenset({"get_market_context"})

_ID = r"(?:acc|evt|trd|flg|case|scn)_[0-9A-Za-z]+"
_FINGERPRINT = r"[a-z]+_fp_[0-9a-f]{6}"
_ADDRESS = r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
_TOKEN = re.compile(rf"\b(?:{_ID}|{_FINGERPRINT}|{_ADDRESS})\b")
_WHOLE_TOKEN = re.compile(rf"(?:{_ID}|{_FINGERPRINT}|{_ADDRESS})")
_ISO = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?"
_CLOCK = r"(?<![\d:.])\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?![\d:])"
_DATE = r"(?<![\d-])\d{4}-\d{2}-\d{2}(?![\d-]|T)"
_TIMES = re.compile(rf"(?P<iso>{_ISO})|(?P<clock>{_CLOCK})|(?P<date>{_DATE})")
_WHOLE_ISO = re.compile(_ISO)


class RecordedCall(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    arguments: dict[str, Any]


class RecordedItem(BaseModel):
    """One item of the recorded conversation after the opening message."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["model", "tool_result", "user_text"]
    text: str = ""
    tool_calls: list[RecordedCall] = []
    input_tokens: int | None = None
    output_tokens: int | None = None
    name: str = ""
    content: dict[str, Any] = {}
    is_error: bool = False


class RecordedInvestigation(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    recorded_at: AwareDatetime
    # The flag as the model saw it in the opening message.
    flag: dict[str, Any]
    items: list[RecordedItem]

    @classmethod
    def from_conversation(
        cls, history: list[Item], *, model: str, recorded_at: datetime
    ) -> "RecordedInvestigation":
        """A finished conversation: the opening message, then every turn and result."""
        opening = history[0]
        assert isinstance(opening, UserText)
        items = []
        for item in history[1:]:
            if isinstance(item, ModelTurn):
                items.append(
                    RecordedItem(
                        kind="model",
                        text=item.text,
                        tool_calls=[
                            RecordedCall(name=c.name, arguments=c.arguments)
                            for c in item.tool_calls
                        ],
                        input_tokens=item.input_tokens,
                        output_tokens=item.output_tokens,
                    )
                )
            elif isinstance(item, ToolResult):
                items.append(
                    RecordedItem(
                        kind="tool_result",
                        name=item.name,
                        content=item.content,
                        is_error=item.is_error,
                    )
                )
            else:
                items.append(RecordedItem(kind="user_text", text=item.text))
        return cls(model=model, recorded_at=recorded_at, flag=facts(opening), items=items)

    @property
    def key(self) -> str:
        return signature(self.flag)


def facts(opening: UserText) -> dict[str, Any]:
    """The flag facts at the end of the opening message (see `app.agent.prompts.opening`)."""
    return json.loads(opening.text.splitlines()[-1])  # type: ignore[no-any-return]


def signature(flag: dict[str, Any]) -> str:
    """What identifies a recorded flag: rule, severity, how many accounts and events, and the
    reason with IDs, devices, addresses and times taken out."""
    reason = _TIMES.sub("<time>", _TOKEN.sub("<id>", flag["reason"]))
    parts = (
        flag["rule"],
        flag["severity"],
        str(len(flag["account_ids"])),
        str(len(flag["triggering_event_ids"])),
        reason,
    )
    return " | ".join(parts)


def _parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _format_like(moment: datetime, original: str) -> str:
    """`moment` written the way `original` was: same zone suffix, same fractional digits."""
    fraction = original.split(".")[1] if "." in original.split("T")[-1] else ""
    digits = len(re.match(r"\d*", fraction).group()) if fraction else 0  # type: ignore[union-attr]
    text = moment.strftime("%Y-%m-%dT%H:%M:%S")
    if digits:
        text += f"{moment.microsecond / 1e6:.{digits}f}"[1:]
    if original.endswith("Z"):
        text += "Z"
    elif re.search(r"[+-]\d{2}:\d{2}$", original):
        text += original[-6:]
    return text


class _Translation:
    """What this run's IDs, times, devices, addresses and instruments were in the recording."""

    def __init__(self, recorded: dict[str, Any], current: dict[str, Any]) -> None:
        self.tokens: dict[str, str] = {recorded["flag_id"]: current["flag_id"]}
        for key in ("account_ids", "triggering_event_ids"):
            for old, new in zip(recorded[key], current[key], strict=True):
                self._learn_token(old, new)
        self._deltas: list[timedelta] = []
        self._flag_delta = _parse_time(current["raised_at"]) - _parse_time(recorded["raised_at"])
        self._reference = _parse_time(recorded["raised_at"])

    @property
    def delta(self) -> timedelta:
        """How far this run is from the recording in time: the median over the times learned
        from tool results, or the flags' times before any."""
        if not self._deltas:
            return self._flag_delta
        return statistics.median_low(self._deltas)

    def _learn_token(self, old: str, new: str) -> None:
        known = self.tokens.setdefault(old, new)
        if known != new:
            raise NotRecorded(f"{old} stands for both {known} and {new}")

    # --- learning from tool results ---

    def align(self, recorded: Any, current: Any, where: str) -> None:
        if isinstance(recorded, dict) and isinstance(current, dict):
            if recorded.keys() != current.keys():
                raise NotRecorded(f"{where}: different fields")
            for key in recorded:
                self.align(recorded[key], current[key], f"{where}.{key}")
        elif isinstance(recorded, list) and isinstance(current, list):
            if len(recorded) != len(current):
                raise NotRecorded(f"{where}: {len(current)} items, recorded {len(recorded)}")
            for index, (old, new) in enumerate(zip(recorded, current, strict=True)):
                self.align(old, new, f"{where}[{index}]")
        elif isinstance(recorded, str) and isinstance(current, str):
            if recorded == current:
                if _WHOLE_TOKEN.fullmatch(recorded):
                    self._learn_token(recorded, current)  # a past case's ID stands for itself
                return
            if _WHOLE_TOKEN.fullmatch(recorded) and _WHOLE_TOKEN.fullmatch(current):
                self._learn_token(recorded, current)
            elif _WHOLE_ISO.fullmatch(recorded) and _WHOLE_ISO.fullmatch(current):
                self._deltas.append(_parse_time(current) - _parse_time(recorded))
            else:
                raise NotRecorded(f"{where}: {current!r}, recorded {recorded!r}")
        elif recorded != current:
            raise NotRecorded(f"{where}: {current!r}, recorded {recorded!r}")

    # --- translating the recorded turn ---

    def value(self, recorded: Any) -> Any:
        if isinstance(recorded, dict):
            return {key: self.value(item) for key, item in recorded.items()}
        if isinstance(recorded, list):
            return [self.value(item) for item in recorded]
        if isinstance(recorded, str):
            return self.text(recorded)
        return recorded

    def text(self, recorded: str) -> str:
        def token(match: re.Match[str]) -> str:
            found = self.tokens.get(match.group())
            if found is None:
                raise NotRecorded(f"the recording mentions {match.group()}, unseen in this run")
            return found

        def moment(match: re.Match[str]) -> str:
            original = match.group()
            if match.group("iso"):
                return _format_like(_parse_time(original) + self.delta, original)
            if match.group("date"):
                day = datetime.fromisoformat(original).replace(tzinfo=self._reference.tzinfo)
                return (day + self._day_shift()).strftime("%Y-%m-%d")
            return self._clock(original)

        return _TIMES.sub(moment, _TOKEN.sub(token, recorded))

    def _day_shift(self) -> timedelta:
        start = self._reference
        return timedelta(days=((start + self.delta).date() - start.date()).days)

    def _clock(self, original: str) -> str:
        hours, minutes, *rest = original.split(":")
        if int(hours) > 23 or int(minutes) > 59:
            return original  # a ratio or score, not a time of day
        seconds = float(rest[0]) if rest else 0.0
        base = self._reference.replace(
            hour=int(hours), minute=int(minutes), second=0, microsecond=0
        ) + timedelta(seconds=seconds)
        shifted = base + self.delta
        if not rest:
            return shifted.strftime("%H:%M")
        if "." in rest[0]:
            digits = len(rest[0].split(".")[1])
            return shifted.strftime("%H:%M:%S") + f"{shifted.microsecond / 1e6:.{digits}f}"[1:]
        return shifted.strftime("%H:%M:%S")


class ReplayLLM:
    """Serves recorded investigations. Stateless between calls: every turn is worked out from
    the conversation so far, so one instance serves any number of investigations at once."""

    mode: Literal["live", "recorded", "scripted"] = "recorded"

    def __init__(self, recordings: Iterable[RecordedInvestigation]) -> None:
        self._by_key: dict[str, RecordedInvestigation] = {}
        for recording in recordings:
            self._by_key.setdefault(recording.key, recording)
        models = sorted({recording.model for recording in self._by_key.values()})
        self.model = ", ".join(models) or "no recordings"

    @classmethod
    def load(cls, directory: Path = DIRECTORY) -> "ReplayLLM":
        paths = sorted(directory.glob("*.json")) if directory.is_dir() else []
        return cls(RecordedInvestigation.model_validate_json(p.read_text()) for p in paths)

    def __len__(self) -> int:
        return len(self._by_key)

    def find(self, flag: dict[str, Any]) -> RecordedInvestigation | None:
        return self._by_key.get(signature(flag))

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        opening = history[0]
        assert isinstance(opening, UserText)
        current = facts(opening)
        recording = self.find(current)
        if recording is None:
            raise NotRecorded("there is no recorded investigation of a flag like this one")
        translation = _Translation(recording.flag, current)
        for index, item in enumerate(history[1:]):
            if index >= len(recording.items):
                raise NotRecorded("the conversation has gone past the recording")
            recorded = recording.items[index]
            if isinstance(item, ToolResult):
                if recorded.kind != "tool_result" or recorded.name != item.name:
                    raise NotRecorded(f"step {index}: {item.name} was not called here")
                if recorded.is_error != item.is_error:
                    raise NotRecorded(f"step {index}: {item.name} failed differently")
                if item.name not in UNCOMPARED:
                    translation.align(recorded.content, item.content, item.name)
        position = len(history) - 1
        if position >= len(recording.items) or recording.items[position].kind != "model":
            raise NotRecorded("the recording has no turn for this point of the conversation")
        turn = recording.items[position]
        return ModelTurn(
            text=translation.text(turn.text),
            tool_calls=[
                ToolCall(f"rec_{position}_{n}", call.name, translation.value(call.arguments))
                for n, call in enumerate(turn.tool_calls)
            ],
            input_tokens=turn.input_tokens,
            output_tokens=turn.output_tokens,
        )
