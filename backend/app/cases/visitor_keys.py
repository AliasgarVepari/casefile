"""Model keys that visitors lend to the site.

Owner's decisions (13 Dec 2026): the public site has no key of its own and runs in recorded
mode. A visitor can enter their own key; while their page is connected, new flags anywhere on
the site are investigated live with it. The browser keeps the key until the tab closes and the
visitor can delete it at any time.

What the site promises that visitor, and this module keeps:
- The key is held in memory only: never written to disk, logged or sent to another visitor.
  It is forgotten when the visitor deletes it, when their last page disconnects, when the
  provider rejects it, and when it has paid for `investigations` investigations.
- It never appears in an error: anything the provider says is scrubbed before it can reach a
  case file or a log.
- Visitors with keys take turns, and a quota refusal (HTTP 429) pauses only that key.

A visitor is known by the random ID their page made up for its stream. Knowing an ID lets
someone remove that visitor's key, nothing more; a key can never be read back.

Owner's request (14 Dec 2026): the key may be for any of the major providers. The visitor
says which one; each provider has its own client, model and free check of a key.
"""

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol

from pydantic import BaseModel

from app.agent.llm.base import (
    Item,
    KeyRejected,
    LLMClient,
    LLMError,
    ModelTurn,
    RateLimited,
    ToolSpec,
)
from app.domain.clock import Clock, utcnow

# Printable, no spaces, a sane length. Providers' own formats change, so nothing stricter.
_SHAPE = re.compile(r"[A-Za-z0-9_\-.]{20,300}")
VISITOR_ID = re.compile(r"[A-Za-z0-9\-]{8,64}")
REDACTED = "[key removed]"


class NotConnected(Exception):
    """The visitor has no open stream, so there is nothing to tie the key's lifetime to."""


class TooManyKeys(Exception):
    """The site already holds as many visitors' keys as it is willing to."""


class BadKey(Exception):
    """The key has the wrong shape or the provider does not accept it. The message is for the
    visitor and never contains the key."""


class KeyedModels(Protocol):
    """One provider, for keys that visitors lend."""

    # The provider's name as the page shows it, and the model its keys are used with.
    label: str
    model: str

    def client(self, key: str) -> LLMClient: ...

    async def check(self, key: str) -> None:
        """Raises `KeyRejected` if the provider does not accept the key."""


class KeyProvider(BaseModel):
    """A provider whose keys the site takes, for the page's list."""

    id: str
    label: str
    model: str


class KeyState(BaseModel):
    """What one visitor is told about their own key."""

    # Whether the site holds the key now.
    active: bool
    # Whose key it is and the model it pays for, while the site holds it.
    provider: str | None = None
    model: str | None = None
    # Investigations it will still pay for.
    left: int | None = None
    # Why it is paused or gone, in words for the page.
    note: str | None = None


@dataclass
class _Lent:
    key: str
    # The provider's name, for what the visitor is told.
    provider: str
    client: LLMClient
    left: int
    paused_until: datetime | None = None

    def __repr__(self) -> str:  # a dataclass would print the key
        return f"_Lent(left={self.left})"


class _Guarded:
    """One visitor's model client. A rejected key is dropped and a refused one paused, and the
    key is scrubbed from every error before anyone else can see it."""

    def __init__(self, keys: "VisitorKeys", visitor: str, lent: _Lent) -> None:
        self._keys = keys
        self._visitor = visitor
        self._lent = lent
        self.model: str = lent.client.model
        self.mode: Literal["live", "recorded", "scripted"] = lent.client.mode

    def _clean(self, error: Exception) -> str:
        return str(error).replace(self._lent.key, REDACTED)

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        # `from None` throughout: the original error may carry the key in its text.
        try:
            return await self._lent.client.next_turn(system, history, tools)
        except KeyRejected as error:
            self._keys.rejected(self._visitor, self._lent)
            raise KeyRejected(self._clean(error)) from None
        except RateLimited as error:
            self._keys.refused(self._visitor, self._lent)
            raise RateLimited(self._clean(error)) from None
        except LLMError as error:
            raise type(error)(self._clean(error)) from None


class VisitorKeys:
    def __init__(
        self,
        models: Mapping[str, KeyedModels] | None,
        *,
        investigations: int = 50,
        most: int = 20,
        pause_s: float = 600.0,
        clock: Clock = utcnow,
    ) -> None:
        """`models` is each provider whose keys the site takes, by the ID the page sends; the
        first is the one assumed when a visitor names none. None or empty when visitors cannot
        lend keys at all."""
        self._models: dict[str, KeyedModels] = dict(models or {})
        self._investigations = investigations
        self._most = most
        self._pause = timedelta(seconds=pause_s)
        self._clock = clock
        self._streams: Counter[str] = Counter()
        # Insertion order is the order of turns: a key that is used moves to the back.
        self._lent: dict[str, _Lent] = {}
        # Why a visitor's key is gone, kept until they disconnect or lend another.
        self._notes: dict[str, str] = {}

    def __repr__(self) -> str:
        return f"VisitorKeys(keys={len(self._lent)}, visitors={len(self._streams)})"

    @property
    def enabled(self) -> bool:
        return bool(self._models)

    @property
    def providers(self) -> list[KeyProvider]:
        return [
            KeyProvider(id=name, label=models.label, model=models.model)
            for name, models in self._models.items()
        ]

    @property
    def count(self) -> int:
        return len(self._lent)

    @property
    def investigations(self) -> int:
        return self._investigations

    def _next(self) -> _Lent | None:
        return next((lent for lent in self._lent.values() if not self._paused(lent)), None)

    @property
    def mode(self) -> Literal["live", "recorded", "scripted"]:
        lent = self._next()
        return "live" if lent is None else lent.client.mode

    @property
    def model(self) -> str | None:
        lent = self._next()
        return None if lent is None else lent.client.model

    def connect(self, visitor: str) -> None:
        self._streams[visitor] += 1

    def disconnect(self, visitor: str) -> None:
        self._streams[visitor] -= 1
        if self._streams[visitor] <= 0:
            del self._streams[visitor]
            self._lent.pop(visitor, None)
            self._notes.pop(visitor, None)

    async def add(self, visitor: str, key: str, provider: str | None = None) -> KeyState:
        if not self._models:
            raise BadKey("this site does not take visitors' keys")
        models = self._models.get(provider or next(iter(self._models)))
        if models is None:
            raise BadKey("this site does not take keys for that provider")
        if visitor not in self._streams:
            raise NotConnected(visitor)
        if not _SHAPE.fullmatch(key):
            raise BadKey("that does not look like an API key")
        if visitor not in self._lent and len(self._lent) >= self._most:
            raise TooManyKeys(self._most)
        try:
            await models.check(key)
        except KeyRejected:
            raise BadKey(f"{models.label} does not accept that key") from None
        except LLMError as error:
            reason = str(error).replace(key, REDACTED)
            raise BadKey(f"the key could not be checked: {reason}") from None
        if visitor not in self._streams:  # they left while the provider was answering
            raise NotConnected(visitor)
        self._lent.pop(visitor, None)
        self._lent[visitor] = _Lent(key, models.label, models.client(key), self._investigations)
        self._notes.pop(visitor, None)
        state = self.state(visitor)
        assert state is not None
        return state

    def remove(self, visitor: str) -> None:
        self._lent.pop(visitor, None)
        self._notes.pop(visitor, None)

    def state(self, visitor: str) -> KeyState | None:
        """What to tell this visitor about their key, or None if they never lent one."""
        lent = self._lent.get(visitor)
        if lent is None:
            note = self._notes.get(visitor)
            return None if note is None else KeyState(active=False, note=note)
        note = None
        if self._paused(lent):
            note = f"{lent.provider} refused your key for quota or billing; it is paused"
        return KeyState(
            active=True,
            provider=lent.provider,
            model=lent.client.model,
            left=lent.left,
            note=note,
        )

    def ready(self) -> bool:
        """Whether some visitor's key can pay for an investigation now."""
        return self._next() is not None

    def take(self) -> LLMClient | None:
        """A model client on the key whose turn it is, using up one of its investigations."""
        for visitor, lent in self._lent.items():
            if self._paused(lent):
                continue
            lent.left -= 1
            del self._lent[visitor]
            if lent.left > 0:
                self._lent[visitor] = lent  # to the back of the line
            else:
                self._notes[visitor] = (
                    f"your key has paid for {self._investigations} investigations and was "
                    "removed; add it again to carry on"
                )
            return _Guarded(self, visitor, lent)
        return None

    def rejected(self, visitor: str, lent: _Lent) -> None:
        if self._lent.get(visitor) is lent:
            del self._lent[visitor]
        if visitor in self._streams:
            self._notes[visitor] = f"{lent.provider} rejected your key, so it was removed"

    def refused(self, visitor: str, lent: _Lent) -> None:
        lent.paused_until = self._clock() + self._pause

    def _paused(self, lent: _Lent) -> bool:
        return lent.paused_until is not None and self._clock() < lent.paused_until
