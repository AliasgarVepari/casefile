"""Builds the world and runs its background tasks for the lifetime of the app."""

import asyncio
import logging
import random
from collections.abc import Coroutine
from typing import Any

from pydantic import BaseModel

from app.bus import InMemoryBus
from app.config import Settings
from app.domain.ids import IdGenerator
from app.domain.market import PriceSource
from app.market import DEFAULT_SYMBOLS, PriceBook, RandomWalkFeed
from app.simulator import AccountFactory, BackgroundTraffic, TrafficConfig, World
from app.store import AccountStore, Database, EventStore
from app.store.writer import StoreWriter

logger = logging.getLogger(__name__)


class WorldStatus(BaseModel):
    accounts: int
    events_stored: int
    price_source: PriceSource


def _report_crash(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.error("background task %s died", task.get_name(), exc_info=task.exception())


class Runtime:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._producers: list[asyncio.Task[None]] = []
        self._consumers: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        settings = self.settings
        rng = random.Random(settings.seed)

        # Every start is a new world: old events would not match the new population.
        self.db = Database(settings.database_path)
        await self.db.create_schema(fresh=True)
        self.events = EventStore(self.db)
        self.accounts = AccountStore(self.db)

        self.bus = InMemoryBus()
        # Consumers subscribe before any producer starts, so nothing is published unheard.
        self.writer = StoreWriter(self.bus, self.events, self.accounts)

        factory = AccountFactory(rng)
        population = factory.generate(settings.population_size)
        await self.accounts.upsert_many(population)
        self.world = World(population, factory, rng)

        self.prices = PriceBook()
        self.feed = RandomWalkFeed(
            DEFAULT_SYMBOLS,
            self.prices,
            self.bus,
            rng=random.Random(settings.seed),
            interval_s=settings.tick_interval_s,
        )
        self.feed.prime()

        self.traffic = BackgroundTraffic(
            self.world,
            self.prices,
            self.bus,
            IdGenerator(),
            rng=rng,
            config=TrafficConfig(
                min_eps=settings.traffic_min_eps, max_eps=settings.traffic_max_eps
            ),
        )

        self._consumers = [
            self._spawn(self.writer.run_events(), "event-store"),
            self._spawn(self.writer.run_accounts(), "account-store"),
        ]
        if settings.simulator_enabled:
            self._producers = [
                self._spawn(self.feed.run(), "price-feed"),
                self._spawn(self.traffic.run(), "background-traffic"),
            ]

    async def stop(self) -> None:
        # Producers first, then let consumers finish what is already queued.
        for task in self._producers:
            task.cancel()
        await asyncio.gather(*self._producers, return_exceptions=True)
        await self.bus.close()
        if self._consumers:
            _, unfinished = await asyncio.wait(self._consumers, timeout=5)
            for task in unfinished:
                task.cancel()
            await asyncio.gather(*unfinished, return_exceptions=True)
        await self.db.dispose()

    def status(self) -> WorldStatus:
        return WorldStatus(
            accounts=len(self.world.states),
            events_stored=self.writer.events_stored,
            price_source="simulated",
        )

    @staticmethod
    def _spawn(work: Coroutine[Any, Any, None], name: str) -> asyncio.Task[None]:
        task = asyncio.create_task(work, name=name)
        task.add_done_callback(_report_crash)
        return task
