import asyncio
import random
from typing import Any

import pytest

from app.bus import InMemoryBus
from app.bus.topics import TICKS
from app.domain.market import PriceSource, Tick
from app.market import MarketFeed, PriceBook, SymbolSpec
from app.market.deriv import DerivConfig
from tests.fake_deriv import SUBSCRIPTION_ID, FakeDeriv
from tests.helpers import FakeClock, until

pytestmark = pytest.mark.anyio

DEFAULTS = (
    SymbolSpec(symbol="R_50", start=250.0, pip_size=4, volatility=0.0005),
    SymbolSpec(symbol="R_100", start=1400.0, pip_size=2, volatility=0.001),
)


class Harness:
    def __init__(self, *, live: bool = True, fallback_after_s: float = 0.05) -> None:
        self.server = FakeDeriv()
        self.bus = InMemoryBus()
        self.prices = PriceBook()
        self.ticks = self.bus.subscribe(TICKS, name="test")
        self.feed = MarketFeed(
            self.prices,
            self.bus,
            live=live,
            deriv=DerivConfig(preferred_symbols=("R_50", "R_75", "R_100"), stale_after_s=5.0),
            connect=self.server.connect,
            fallback_specs=DEFAULTS,
            fallback_after_s=fallback_after_s,
            interval_s=0.01,
            clock=FakeClock(),
            rng=random.Random(1),
            sleep=self._sleep,
        )
        self.task: asyncio.Task[None] | None = None

    async def _sleep(self, _seconds: float) -> None:
        await asyncio.sleep(0.001)

    async def __aenter__(self) -> "Harness":
        self.task = asyncio.create_task(self.feed.run())
        return self

    async def __aexit__(self, *_: Any) -> None:
        assert self.task is not None
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def next_tick(self) -> Tick:
        return await asyncio.wait_for(anext(self.ticks), 2)

    async def ticks_during(self, seconds: float) -> list[Tick]:
        """Everything published from now until `seconds` have passed."""
        seen: list[Tick] = []
        try:
            async with asyncio.timeout(seconds):
                while True:
                    seen.append(await anext(self.ticks))
        except TimeoutError:
            return seen

    async def go_live(self, connection_number: int, **quotes: float) -> None:
        """Wait for the nth connection to subscribe, then tick each symbol once."""
        await until(lambda: self.server.subscribed(connection_number))
        for symbol, quote in quotes.items():
            self.server.connections[connection_number - 1].tick(symbol, quote)
            assert (await self.next_tick()).source == "live"

    def lose_the_feed(self) -> None:
        self.server.refusing = True
        assert self.server.latest is not None
        self.server.latest.drop()


async def test_there_is_no_price_source_before_the_first_tick() -> None:
    h = Harness(fallback_after_s=5)
    async with h:
        await until(h.server.subscribed)

        assert h.feed.source is None
        assert h.prices.symbols() == []


async def test_while_the_live_feed_works_no_price_is_simulated() -> None:
    async with Harness(fallback_after_s=0.2) as h:
        await h.go_live(1, R_50=81.61)
        h.server.connections[0].tick("R_100", 503.26, pip_size=2)

        later = await h.ticks_during(0.4)  # twice the wait before falling back

        assert [t.source for t in later] == ["live"]
        assert h.feed.source == "live"


async def test_with_no_feed_at_startup_prices_are_simulated_and_say_so() -> None:
    h = Harness()
    h.server.refusing = True
    async with h:
        seen = [await h.next_tick() for _ in range(6)]

        assert {t.source for t in seen} == {"simulated"}
        assert {t.symbol for t in seen} == {"R_50", "R_100"}
        assert h.feed.source == "simulated"
        assert h.server.connections == []


async def test_when_the_feed_drops_simulated_prices_carry_on_from_the_last_live_ones() -> None:
    async with Harness() as h:
        await h.go_live(1, R_50=81.61, R_75=40123.5)

        h.lose_the_feed()
        seen = [await h.next_tick() for _ in range(6)]

        assert {t.source for t in seen} == {"simulated"}
        # Only symbols that had a live price are simulated; R_100 never ticked.
        assert {t.symbol for t in seen} == {"R_50", "R_75"}
        first = {t.symbol: t for t in reversed(seen)}
        assert first["R_50"].quote == pytest.approx(81.61, rel=0.01)
        assert first["R_75"].quote == pytest.approx(40123.5, rel=0.01)
        assert first["R_50"].pip_size == 4
        assert h.feed.source == "simulated"
        assert sorted(h.prices.symbols()) == ["R_50", "R_75"]


async def test_when_the_feed_comes_back_simulation_stops() -> None:
    async with Harness() as h:
        await h.go_live(1, R_50=81.61)
        h.lose_the_feed()
        while (await h.next_tick()).source != "simulated":
            pass

        h.server.refusing = False
        await until(lambda: h.server.subscribed(2))
        h.server.connections[1].tick("R_50", 81.75)
        while (tick := await h.next_tick()).source != "live":
            pass
        after = await h.ticks_during(0.1)

        assert tick.quote == 81.75
        assert after == []  # ten simulated ticks would have fitted in that time
        assert h.feed.source == "live"
        assert h.prices.latest("R_50") == tick


async def test_a_short_interruption_does_not_switch_to_simulated_prices() -> None:
    async with Harness(fallback_after_s=0.5) as h:
        await h.go_live(1, R_50=81.61)

        h.server.connections[0].drop()  # the server is still there, so the reconnect works
        await h.go_live(2, R_50=81.62)

        assert h.feed.source == "live"
        assert await h.ticks_during(0.05) == []


async def test_live_prices_replace_the_symbols_a_startup_simulation_was_using() -> None:
    h = Harness()
    h.server.refusing = True
    async with h:
        await h.next_tick()
        assert sorted(h.prices.symbols()) == ["R_100", "R_50"]

        h.server.refusing = False
        await until(lambda: h.server.subscribed(1))
        h.server.connections[0].tick("R_75", 40123.5)
        while (await h.next_tick()).source != "live":
            pass

        # R_50 and R_100 hold stale simulated prices; only what is live now may be traded.
        assert h.prices.symbols() == ["R_75"]
        assert h.prices.latest("R_50") is not None


async def test_in_simulated_mode_the_live_feed_is_never_contacted() -> None:
    async with Harness(live=False) as h:
        seen = [await h.next_tick() for _ in range(4)]

        assert {t.source for t in seen} == {"simulated"}
        assert h.feed.source == "simulated"
        assert h.server.attempts == 0


async def test_stopping_the_feed_hangs_up_the_live_connection() -> None:
    h = Harness()
    async with h:
        await h.go_live(1, R_50=81.61)

    connection = h.server.connections[0]
    assert connection.sent[-1] == {"forget": SUBSCRIPTION_ID, "req_id": 3}
    assert connection.closed


def test_the_price_book_offers_only_symbols_priced_by_the_feed_in_charge() -> None:
    def tick(symbol: str, source: PriceSource) -> Tick:
        return Tick(symbol=symbol, quote=1.0, bid=1.0, ask=1.0, epoch=1, pip_size=2, source=source)

    prices = PriceBook()
    assert prices.source is None
    assert prices.symbols() == []

    prices.update(tick("R_50", "simulated"))
    prices.update(tick("R_75", "simulated"))
    assert prices.symbols() == ["R_50", "R_75"]

    prices.update(tick("R_75", "live"))

    assert prices.source == "live"
    assert prices.symbols() == ["R_75"]
    assert prices.latest("R_50") is not None  # an open trade on it can still be settled
