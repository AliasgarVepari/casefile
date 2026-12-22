"""`GET /api/stream`: server-sent events for the page.

Each browser gets its own lossy subscriptions: if a tab falls behind, its oldest messages are
dropped, and the simulator never waits for it. A status message (the world's counters and
events per second) is sent on connecting and then every few seconds, so the page shows
something at once and notices if the stream stalls.

Message kinds: `status`, `event`, `tick`, `flag`, `case`. The data line is the JSON of the
same model the REST endpoints return. A quiet stream (`quiet=true`, the console's) carries
only `status` and `case`: enough to hold the visitor's key and to hear when the world ends.
When the world stops (a reset, or the server stopping) a last `reset` message says why,
`{"reason": ...}`, and the stream ends.
"""

import asyncio
import itertools
import json
from collections.abc import AsyncIterator, Callable, Collection
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.bus.base import EventBus, Topic
from app.bus.topics import CASES, EVENTS, FLAGS, TICKS
from app.cases.visitor_keys import VISITOR_ID, VisitorKeys
from app.runtime import Runtime, WorldStatus

router = APIRouter()

_TOPICS: tuple[tuple[str, Topic[Any]], ...] = (
    ("event", EVENTS),
    ("tick", TICKS),
    ("flag", FLAGS),
    ("case", CASES),
)
QUIET = ("case",)
_browser_numbers = itertools.count(1)


def _format(kind: str, message: BaseModel) -> str:
    return f"event: {kind}\ndata: {message.model_dump_json()}\n\n"


class StreamLimit:
    """At most `most` streams open at once, so visitors cannot exhaust the server."""

    def __init__(self, most: int) -> None:
        self._most = most
        self.open = 0

    def acquire(self) -> bool:
        if self.open >= self._most:
            return False
        self.open += 1
        return True

    def release(self) -> None:
        self.open = max(0, self.open - 1)


async def sse_messages(
    bus: EventBus,
    status: Callable[[], BaseModel],
    *,
    status_every_s: float = 2.0,
    max_queue: int = 200,
    ended: Callable[[], str] = lambda: "the server is restarting",
    kinds: Collection[str] | None = None,
) -> AsyncIterator[str]:
    """`kinds` limits the message kinds besides status (all of them when None). Keep at least
    one: the stream learns that the world has ended from its subscriptions closing."""
    browser = next(_browser_numbers)
    subscriptions = [
        (
            kind,
            bus.subscribe(topic, name=f"browser-{browser}-{kind}", lossy=True, max_queue=max_queue),
        )
        for kind, topic in _TOPICS
        if kinds is None or kind in kinds
    ]
    outbox: asyncio.Queue[str | None] = asyncio.Queue(maxsize=max_queue)

    async def pump(kind: str, subscription: AsyncIterator[BaseModel]) -> None:
        # When the outbox is full this waits, and the lossy subscription drops instead.
        async for message in subscription:
            await outbox.put(_format(kind, message))

    async def beat() -> None:
        while True:
            await asyncio.sleep(status_every_s)
            await outbox.put(_format("status", status()))

    async def end() -> None:
        # Subscriptions end only when the bus closes: the world has stopped.
        await asyncio.gather(*pumps)
        await outbox.put(None)

    pumps = [asyncio.create_task(pump(kind, sub)) for kind, sub in subscriptions]
    tasks = [*pumps, asyncio.create_task(beat()), asyncio.create_task(end())]
    try:
        yield _format("status", status())
        while (message := await outbox.get()) is not None:
            yield message
        yield f"event: reset\ndata: {json.dumps({'reason': ended()})}\n\n"
    finally:
        for task in tasks:
            task.cancel()
        for _, subscription in subscriptions:
            subscription.close()
        await asyncio.gather(*tasks, return_exceptions=True)


def personal_status(
    status: Callable[[], WorldStatus], keys: VisitorKeys, visitor: str | None
) -> Callable[[], WorldStatus]:
    """The world's status, plus what this one visitor may know about their own key."""
    if visitor is None:
        return status
    return lambda: status().model_copy(update={"your_key": keys.state(visitor)})


@router.get("/stream")
async def stream(
    request: Request,
    visitor: Annotated[str | None, Query(max_length=64)] = None,
    quiet: bool = False,
) -> StreamingResponse:
    """`visitor` is a random ID the page makes up. A key the visitor lends is tied to it and
    forgotten when their last stream closes. The console opens a quiet one, so a key lent from
    the live page and lent again from the console outlives the move between them."""
    runtime: Runtime | None = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(503, "the world is not running")
    if visitor is not None and not VISITOR_ID.fullmatch(visitor):
        raise HTTPException(422, "visitor must be 8 to 64 letters, digits or dashes")
    limit: StreamLimit = request.app.state.stream_limit
    if not limit.acquire():
        raise HTTPException(503, "too many open streams; try again shortly")
    keys: VisitorKeys = request.app.state.visitor_keys
    if visitor is not None:
        keys.connect(visitor)

    async def body() -> AsyncIterator[str]:
        try:
            async for message in sse_messages(
                runtime.bus,
                personal_status(runtime.status, keys, visitor),
                ended=lambda: runtime.ended_because,
                kinds=QUIET if quiet else None,
            ):
                yield message
        finally:
            limit.release()
            if visitor is not None:
                keys.disconnect(visitor)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        # No caching, and no buffering by any proxy in front of the app.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
