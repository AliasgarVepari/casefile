import asyncio
from collections import defaultdict
from contextlib import suppress
from typing import Any

from app.bus.base import Topic

_CLOSED = object()


class InMemorySubscription[T]:
    def __init__(self, bus: "InMemoryBus", topic: str, name: str, lossy: bool, max_queue: int):
        self.name = name
        self.dropped = 0
        self._bus = bus
        self._topic = topic
        self._lossy = lossy
        self._queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=max_queue)
        self._closed = False

    def __aiter__(self) -> "InMemorySubscription[T]":
        return self

    async def __anext__(self) -> T:
        if self._closed and self._queue.empty():
            raise StopAsyncIteration
        item = await self._queue.get()
        if item is _CLOSED:
            raise StopAsyncIteration
        return item

    async def deliver(self, message: T) -> None:
        if self._closed:
            return
        if not self._lossy:
            await self._queue.put(message)
            return
        while True:
            try:
                self._queue.put_nowait(message)
                return
            except asyncio.QueueFull:
                with suppress(asyncio.QueueEmpty):
                    self._queue.get_nowait()
                    self.dropped += 1

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._bus.remove(self._topic, self)
        # Wake a consumer waiting on an empty queue. If the queue is full the consumer is not
        # waiting, and it stops once it has read what is left.
        with suppress(asyncio.QueueFull):
            self._queue.put_nowait(_CLOSED)


class InMemoryBus:
    """Fan-out to per-subscriber queues inside one process."""

    def __init__(self) -> None:
        self._subscriptions: dict[str, list[InMemorySubscription[Any]]] = defaultdict(list)

    async def publish[T](self, topic: Topic[T], message: T) -> None:
        for subscription in tuple(self._subscriptions.get(topic.name, ())):
            await subscription.deliver(message)

    def subscribe[T](
        self, topic: Topic[T], *, name: str, lossy: bool = False, max_queue: int = 1000
    ) -> InMemorySubscription[T]:
        subscription: InMemorySubscription[T] = InMemorySubscription(
            self, topic.name, name, lossy, max_queue
        )
        self._subscriptions[topic.name].append(subscription)
        return subscription

    def subscribers(self, topic: Topic[Any]) -> int:
        return len(self._subscriptions.get(topic.name, ()))

    def remove(self, topic: str, subscription: InMemorySubscription[Any]) -> None:
        with suppress(ValueError):
            self._subscriptions[topic].remove(subscription)

    async def close(self) -> None:
        for subscriptions in tuple(self._subscriptions.values()):
            for subscription in tuple(subscriptions):
                subscription.close()
