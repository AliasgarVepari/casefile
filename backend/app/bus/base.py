"""The EventBus contract. The pipeline depends on this, never on a concrete bus.

The in-memory bus implements it today. A Redis Streams bus can implement it later: a topic maps
to a stream and a subscription name maps to a consumer group.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Topic[T]:
    """A named channel that carries messages of one type."""

    name: str


class Subscription[T](Protocol):
    name: str
    dropped: int

    def __aiter__(self) -> AsyncIterator[T]: ...

    async def __anext__(self) -> T: ...

    def close(self) -> None:
        """Stop receiving. Messages already queued are still delivered, then iteration ends."""
        ...


class EventBus(Protocol):
    async def publish[T](self, topic: Topic[T], message: T) -> None: ...

    def subscribe[T](
        self, topic: Topic[T], *, name: str, lossy: bool = False, max_queue: int = 1000
    ) -> Subscription[T]:
        """Start receiving messages published from now on.

        A lossless subscriber (the default) is never skipped: if it falls behind, publishers
        wait for it. Use it for consumers that must see everything, such as the event store.

        A lossy subscriber never slows a publisher: if it falls behind, its oldest unread
        messages are dropped and counted. Use it for browsers.
        """
        ...

    async def close(self) -> None: ...
