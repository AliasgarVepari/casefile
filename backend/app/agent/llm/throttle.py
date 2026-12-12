"""A per-minute cap on model requests, shared by every investigation.

Free-tier quotas count requests per minute per project. Staying under the cap on our side
avoids refusals that would end an investigation. A request that would have to wait longer
than `max_wait_s` is refused straight away as rate limited, rather than eat into the
investigation's time limit.
"""

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable

from app.agent.llm.base import Item, LLMClient, ModelTurn, RateLimited, ToolSpec

WINDOW_S = 60.0


class Throttled:
    def __init__(
        self,
        inner: LLMClient,
        per_minute: int,
        *,
        max_wait_s: float = 15.0,
        now: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if per_minute < 1:
            raise ValueError("per_minute must be at least 1")
        self.inner = inner
        self.model = inner.model
        self.mode = inner.mode
        self._limit = per_minute
        self._max_wait_s = max_wait_s
        self._now = now
        self._sleep = sleep
        # Start times of requests made or booked, oldest first.
        self._starts: deque[float] = deque()

    @property
    def max_wait_s(self) -> float:
        return self._max_wait_s

    def _book(self) -> float:
        """Reserve the earliest start time the limit allows. Returns the wait."""
        now = self._now()
        while self._starts and self._starts[0] <= now - WINDOW_S:
            self._starts.popleft()
        start = now
        if len(self._starts) >= self._limit:
            start = max(now, self._starts[-self._limit] + WINDOW_S)
        wait = start - now
        if wait > self._max_wait_s:
            raise RateLimited(
                f"over {self._limit} requests per minute; the next slot is in {wait:.0f} s"
            )
        self._starts.append(start)
        return wait

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        # Booking is synchronous, so concurrent investigations cannot take the same slot.
        wait = self._book()
        if wait > 0:
            await self._sleep(wait)
        return await self.inner.next_turn(system, history, tools)
