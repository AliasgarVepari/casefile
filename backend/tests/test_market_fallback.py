import asyncio
import random

import pytest

from app.bus import InMemoryBus
from app.bus.topics import TICKS
from app.market import PriceBook, RandomWalkFeed, SymbolSpec
from tests.helpers import FakeClock

SPECS = (
    SymbolSpec(symbol="R_50", start=250.0, pip_size=4, volatility=0.0005),
    SymbolSpec(symbol="R_100", start=1400.0, pip_size=2, volatility=0.001),
)


def make_feed(clock: FakeClock, seed: int = 1, interval_s: float = 1.0) -> RandomWalkFeed:
    return RandomWalkFeed(
        SPECS,
        PriceBook(),
        InMemoryBus(),
        clock=clock,
        rng=random.Random(seed),
        interval_s=interval_s,
    )


def test_ticks_are_labelled_simulated_and_shaped_like_market_ticks(clock: FakeClock) -> None:
    tick = make_feed(clock).next_tick("R_50")

    assert tick.symbol == "R_50"
    assert tick.source == "simulated"
    assert tick.epoch == int(clock().timestamp())
    assert tick.pip_size == 4
    assert tick.bid < tick.quote < tick.ask
    assert tick.quote == round(tick.quote, 4)


def test_the_walk_moves_but_stays_positive(clock: FakeClock) -> None:
    feed = make_feed(clock)

    quotes = [feed.next_tick("R_100").quote for _ in range(10_000)]

    assert min(quotes) > 0
    assert len(set(quotes)) > 1_000


def test_the_same_seed_gives_the_same_prices(clock: FakeClock) -> None:
    a, b = make_feed(clock, seed=42), make_feed(clock, seed=42)

    assert [a.next_tick("R_50") for _ in range(20)] == [b.next_tick("R_50") for _ in range(20)]


def test_the_price_book_knows_nothing_until_primed(clock: FakeClock) -> None:
    feed = make_feed(clock)
    assert feed.prices.latest("R_50") is None

    feed.prime()

    assert set(feed.prices.symbols()) == {"R_50", "R_100"}
    latest = feed.prices.latest("R_50")
    assert latest is not None and latest.symbol == "R_50"


@pytest.mark.anyio
async def test_running_feed_publishes_every_symbol_and_updates_the_book(clock: FakeClock) -> None:
    bus = InMemoryBus()
    prices = PriceBook()
    feed = RandomWalkFeed(SPECS, prices, bus, clock=clock, rng=random.Random(1), interval_s=0.01)
    ticks = bus.subscribe(TICKS, name="test")

    task = asyncio.create_task(feed.run())
    try:
        seen = [await asyncio.wait_for(anext(ticks), 1) for _ in range(4)]
    finally:
        task.cancel()

    assert {t.symbol for t in seen} == {"R_50", "R_100"}
    assert prices.latest(seen[-1].symbol) is not None
