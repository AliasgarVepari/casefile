import logging
import time
from collections import deque
from collections.abc import Callable

from app.bus.base import EventBus
from app.bus.topics import ACCOUNTS, EVENTS, FLAGS, TICKS
from app.store.accounts import AccountStore
from app.store.events import EventStore
from app.store.flags import FlagStore
from app.store.ticks import TickStore

logger = logging.getLogger(__name__)


class RateMeter:
    """How many things happened per second, over the last `window_s` seconds."""

    def __init__(self, window_s: float = 10.0, now: Callable[[], float] = time.monotonic) -> None:
        self._window_s = window_s
        self._now = now
        self._marks: deque[float] = deque()

    def _forget_old(self, now: float) -> None:
        while self._marks and self._marks[0] <= now - self._window_s:
            self._marks.popleft()

    def mark(self) -> None:
        now = self._now()
        self._marks.append(now)
        self._forget_old(now)

    def rate(self) -> float:
        self._forget_old(self._now())
        return round(len(self._marks) / self._window_s, 1)


class StoreWriter:
    """Persists everything published on the bus.

    It subscribes when it is created, so nothing published afterwards is missed, and it is a
    lossless subscriber, so the simulator slows down rather than outrun the database.
    """

    def __init__(self, bus: EventBus, events: EventStore, accounts: AccountStore) -> None:
        self.events_stored = 0
        self.event_rate = RateMeter()
        self._events = events
        self._accounts = accounts
        self._event_feed = bus.subscribe(EVENTS, name="event-store")
        self._account_feed = bus.subscribe(ACCOUNTS, name="account-store")

    async def run_events(self) -> None:
        async for event in self._event_feed:
            # One bad write must not stop the consumer: a stopped lossless consumer would
            # eventually block every publisher.
            try:
                await self._events.append([event])
            except Exception:
                logger.exception("could not store event %s", event.event_id)
            else:
                self.events_stored += 1
                self.event_rate.mark()

    async def run_accounts(self) -> None:
        async for account in self._account_feed:
            try:
                await self._accounts.upsert_many([account])
            except Exception:
                logger.exception("could not store account %s", account.account_id)


class TickWriter:
    """Persists every tick, and throws away the ones older than the retention window.

    Old ticks are measured against the newest tick's own time, not the wall clock, so the
    writer behaves the same in tests and replays.
    """

    def __init__(
        self, bus: EventBus, ticks: TickStore, *, retention_s: int, prune_every: int = 500
    ) -> None:
        self.ticks_stored = 0
        self._ticks = ticks
        self._retention_s = retention_s
        self._prune_every = prune_every
        self._feed = bus.subscribe(TICKS, name="tick-store")

    async def run(self) -> None:
        async for tick in self._feed:
            try:
                await self._ticks.append([tick])
            except Exception:
                logger.exception("could not store tick for %s", tick.symbol)
                continue
            self.ticks_stored += 1
            if self.ticks_stored % self._prune_every == 0:
                try:
                    await self._ticks.prune(tick.epoch - self._retention_s)
                except Exception:
                    logger.exception("could not prune old ticks")


class FlagWriter:
    """Persists every flag as it is raised and each time its status changes."""

    def __init__(self, bus: EventBus, flags: FlagStore) -> None:
        self._flags = flags
        self._feed = bus.subscribe(FLAGS, name="flag-store")

    async def run(self) -> None:
        async for flag in self._feed:
            try:
                await self._flags.save(flag)
            except Exception:
                logger.exception("could not store flag %s", flag.flag_id)
