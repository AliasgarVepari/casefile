"""Random-walk prices, used when the live feed is unavailable.

Everything this produces is marked source="simulated" so the UI can say so.
"""

import asyncio
import math
import random
from collections.abc import Sequence
from dataclasses import dataclass

from app.bus.base import EventBus
from app.bus.topics import TICKS
from app.domain.clock import Clock, utcnow
from app.domain.market import Tick
from app.market.prices import PriceBook


@dataclass(frozen=True)
class SymbolSpec:
    symbol: str
    start: float
    pip_size: int  # decimal places
    volatility: float  # standard deviation of one step, as a fraction of the price


# Placeholder symbols and price levels. M2 replaces these with symbols read from the live feed.
DEFAULT_SYMBOLS = (
    SymbolSpec(symbol="R_50", start=250.0, pip_size=4, volatility=0.0004),
    SymbolSpec(symbol="R_75", start=61_000.0, pip_size=4, volatility=0.0006),
    SymbolSpec(symbol="R_100", start=1_400.0, pip_size=2, volatility=0.0008),
)


class RandomWalkFeed:
    def __init__(
        self,
        specs: Sequence[SymbolSpec],
        prices: PriceBook,
        bus: EventBus,
        *,
        clock: Clock = utcnow,
        rng: random.Random | None = None,
        interval_s: float = 1.0,
    ) -> None:
        self.prices = prices
        self._specs = {spec.symbol: spec for spec in specs}
        self._quotes = {spec.symbol: spec.start for spec in specs}
        self._bus = bus
        self._clock = clock
        self._rng = rng or random.Random()
        self._interval_s = interval_s

    def next_tick(self, symbol: str) -> Tick:
        spec = self._specs[symbol]
        pip = 10**-spec.pip_size
        # A geometric step keeps the price positive and the moves proportional to its level.
        stepped = self._quotes[symbol] * math.exp(self._rng.gauss(0, spec.volatility))
        quote = max(round(stepped, spec.pip_size), 2 * pip)
        self._quotes[symbol] = quote
        return Tick(
            symbol=symbol,
            quote=quote,
            bid=round(quote - pip, spec.pip_size),
            ask=round(quote + pip, spec.pip_size),
            epoch=int(self._clock().timestamp()),
            pip_size=spec.pip_size,
            source="simulated",
        )

    def prime(self) -> None:
        """Put one tick per symbol in the price book so trades can be priced straight away."""
        for symbol in self._specs:
            self.prices.update(self.next_tick(symbol))

    async def run(self) -> None:
        while True:
            for symbol in self._specs:
                tick = self.next_tick(symbol)
                self.prices.update(tick)
                await self._bus.publish(TICKS, tick)
            await asyncio.sleep(self._interval_s)
