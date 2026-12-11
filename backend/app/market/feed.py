"""Chooses where prices come from: the live feed when it works, a random walk when it does not.

Every tick says which of the two produced it, so nothing downstream can mistake a simulated
price for a real one.
"""

import asyncio
import logging
import random
from collections.abc import Sequence

from app.bus.base import EventBus
from app.domain.clock import Clock, utcnow
from app.domain.market import PriceSource
from app.market.deriv import Connect, DerivConfig, DerivTickClient, Sleep, open_websocket
from app.market.fallback import DEFAULT_SYMBOLS, RandomWalkFeed, SymbolSpec
from app.market.prices import PriceBook

logger = logging.getLogger(__name__)


class MarketFeed:
    def __init__(
        self,
        prices: PriceBook,
        bus: EventBus,
        *,
        live: bool = True,
        deriv: DerivConfig | None = None,
        connect: Connect = open_websocket,
        fallback_specs: Sequence[SymbolSpec] = DEFAULT_SYMBOLS,
        fallback_after_s: float = 5.0,
        fallback_volatility: float = 0.0005,
        interval_s: float = 1.0,
        clock: Clock = utcnow,
        rng: random.Random | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self.prices = prices
        self._bus = bus
        self._fallback_specs = {spec.symbol: spec for spec in fallback_specs}
        self._fallback_after_s = fallback_after_s
        self._fallback_volatility = fallback_volatility
        self._interval_s = interval_s
        self._clock = clock
        self._rng = rng or random.Random()
        self._live_up = asyncio.Event()
        self._live_down = asyncio.Event()
        self._walk: asyncio.Task[None] | None = None
        self._client: DerivTickClient | None = None
        if live:
            self._client = DerivTickClient(
                prices,
                bus,
                config=deriv,
                connect=connect,
                # Its own generator: reconnect jitter must not disturb the simulated prices.
                rng=random.Random(self._rng.getrandbits(32)),
                sleep=sleep,
                on_status=self._live_changed,
            )

    @property
    def source(self) -> PriceSource | None:
        """Where current prices come from, or None if there has been no price yet."""
        return self.prices.source

    async def run(self) -> None:
        if self._client is None:
            await self._simulate()
            return
        live = asyncio.create_task(self._client.run(), name="live-price-feed")
        try:
            while True:
                # A reconnect usually takes a second or two. Only a longer gap is worth
                # covering with made-up prices.
                if not await self._live_within(self._fallback_after_s):
                    logger.warning(
                        "no live prices for %gs: switching to simulated prices",
                        self._fallback_after_s,
                    )
                    await self._simulate()
                    logger.info("live prices are back: simulation stopped")
                await self._live_down.wait()
        finally:
            live.cancel()
            await asyncio.gather(live, return_exceptions=True)

    def _live_changed(self, delivering: bool) -> None:
        if delivering:
            self._live_down.clear()
            self._live_up.set()
            # Stopped here, in the same step as the live tick, so that no simulated price
            # can follow a live one.
            if self._walk is not None:
                self._walk.cancel()
        else:
            self._live_up.clear()
            self._live_down.set()

    async def _live_within(self, seconds: float) -> bool:
        try:
            async with asyncio.timeout(seconds):
                await self._live_up.wait()
        except TimeoutError:
            return False
        return True

    async def _simulate(self) -> None:
        """Run the random walk until live prices arrive (or forever, if there is no live feed)."""
        walk = RandomWalkFeed(
            self._specs(),
            self.prices,
            self._bus,
            clock=self._clock,
            rng=self._rng,
            interval_s=self._interval_s,
        )
        self._walk = task = asyncio.create_task(walk.run(), name="simulated-price-feed")
        try:
            await asyncio.wait({task})
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self._walk = None
        if not task.cancelled() and task.exception() is not None:
            raise task.exception()  # type: ignore[misc]

    def _specs(self) -> list[SymbolSpec]:
        """What to simulate: the symbols the live feed was following, from their last prices.

        If the live feed never delivered anything, the built-in symbols and starting levels.
        """
        specs: list[SymbolSpec] = []
        for symbol in self._client.symbols if self._client else ():
            last = self.prices.latest(symbol)
            if last is None:
                continue
            known = self._fallback_specs.get(symbol)
            specs.append(
                SymbolSpec(
                    symbol=symbol,
                    start=last.quote,
                    pip_size=last.pip_size,
                    volatility=known.volatility if known else self._fallback_volatility,
                )
            )
        return specs or list(self._fallback_specs.values())
