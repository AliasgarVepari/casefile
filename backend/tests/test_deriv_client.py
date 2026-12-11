import asyncio
import logging
import random
from typing import Any

import pytest

from app.bus import InMemoryBus
from app.bus.topics import TICKS
from app.domain.market import Tick
from app.market import PriceBook
from app.market.deriv import (
    PUBLIC_WS_URL,
    DerivConfig,
    DerivTickClient,
    FeedError,
    backoff_delay,
    choose_symbols,
    parse_tick,
)
from tests.fake_deriv import SUBSCRIPTION_ID, FakeDeriv, symbol_entry
from tests.helpers import until

PREFERRED = ("R_50", "R_75", "R_100")

# --- choosing what to subscribe to ---


def test_preferred_symbols_are_chosen_when_they_are_open() -> None:
    active = [symbol_entry(s) for s in ("1HZ100V", "R_100", "R_75", "R_50")]

    assert choose_symbols(active, PREFERRED) == ["R_50", "R_75", "R_100"]


def test_closed_and_suspended_symbols_are_replaced_by_the_most_traded_open_ones() -> None:
    active = [
        symbol_entry("R_50", is_open=False),
        symbol_entry("R_75", suspended=True),
        symbol_entry("R_100"),
        symbol_entry("frxEURUSD", market="forex", trade_count=9_000_000),
        symbol_entry("1HZ10V", trade_count=500),
        symbol_entry("1HZ100V", trade_count=900),
        symbol_entry("R_10", trade_count=900),
    ]

    # Synthetic indices first (they never close), busiest first, ties broken by name.
    assert choose_symbols(active, PREFERRED) == ["R_100", "1HZ100V", "R_10"]


def test_other_markets_are_used_only_when_no_synthetic_index_is_open() -> None:
    active = [
        symbol_entry("R_50", is_open=False),
        symbol_entry("frxEURUSD", market="forex", trade_count=10),
        symbol_entry("frxGBPUSD", market="forex", trade_count=20),
    ]

    assert choose_symbols(active, PREFERRED) == ["frxGBPUSD", "frxEURUSD"]


def test_with_nothing_open_there_is_nothing_to_subscribe_to() -> None:
    with pytest.raises(FeedError):
        choose_symbols([symbol_entry("R_50", is_open=False)], PREFERRED)
    with pytest.raises(FeedError):
        choose_symbols([], PREFERRED)


# --- reading a tick ---

TICK_MESSAGE: dict[str, Any] = {
    "echo_req": {"ticks": ["R_50", "R_100"], "subscribe": 1, "req_id": 2},
    "msg_type": "tick",
    "req_id": 2,
    "subscription": {"id": SUBSCRIPTION_ID},
    "tick": {
        "ask": 503.36,
        "bid": 503.16,
        "epoch": 1796983786,
        "id": SUBSCRIPTION_ID,
        "pip_size": 2,
        "quote": 503.26,
        "symbol": "R_100",
    },
}


def test_a_tick_message_becomes_a_live_tick() -> None:
    assert parse_tick(TICK_MESSAGE) == Tick(
        symbol="R_100",
        quote=503.26,
        bid=503.16,
        ask=503.36,
        epoch=1796983786,
        pip_size=2,
        source="live",
    )


def test_bid_and_ask_default_to_the_quote_when_the_feed_leaves_them_out() -> None:
    tick = {k: v for k, v in TICK_MESSAGE["tick"].items() if k not in ("bid", "ask")}

    parsed = parse_tick({**TICK_MESSAGE, "tick": tick})

    assert parsed is not None
    assert (parsed.bid, parsed.ask) == (503.26, 503.26)


@pytest.mark.parametrize(
    "message",
    [
        {"msg_type": "ping", "ping": "pong"},
        {"msg_type": "tick"},
        {"msg_type": "tick", "tick": {"symbol": "R_100", "pip_size": 2}},
        {"msg_type": "tick", "tick": {**TICK_MESSAGE["tick"], "quote": "not a number"}},
    ],
)
def test_anything_that_is_not_a_usable_tick_is_ignored(message: dict[str, Any]) -> None:
    assert parse_tick(message) is None


# --- waiting between reconnects ---


def test_the_wait_doubles_each_attempt_up_to_a_cap() -> None:
    rng = random.Random(1)

    delays = [backoff_delay(n, base_s=1.0, cap_s=30.0, rng=rng) for n in range(8)]

    ceilings = [1, 2, 4, 8, 16, 30, 30, 30]
    for delay, ceiling in zip(delays, ceilings, strict=True):
        # Jitter spreads reconnects out, but never below half the ceiling.
        assert ceiling / 2 <= delay <= ceiling


# --- the client against a fake server ---


class Harness:
    def __init__(self, server: FakeDeriv | None = None, **config: Any) -> None:
        self.server = server or FakeDeriv()
        self.bus = InMemoryBus()
        self.prices = PriceBook()
        self.ticks = self.bus.subscribe(TICKS, name="test")
        self.delays: list[float] = []
        self.statuses: list[bool] = []
        settings: dict[str, Any] = {"preferred_symbols": PREFERRED, "stale_after_s": 5.0}
        self.client = DerivTickClient(
            self.prices,
            self.bus,
            config=DerivConfig(**{**settings, **config}),
            connect=self.server.connect,
            rng=random.Random(1),
            sleep=self._sleep,
            on_status=self.statuses.append,
        )
        self.task: asyncio.Task[None] | None = None

    async def _sleep(self, seconds: float) -> None:
        self.delays.append(seconds)
        await asyncio.sleep(0.001)

    async def __aenter__(self) -> "Harness":
        self.task = asyncio.create_task(self.client.run())
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.stop()

    async def stop(self) -> None:
        assert self.task is not None
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def next_tick(self) -> Tick:
        return await asyncio.wait_for(anext(self.ticks), 2)


@pytest.mark.anyio
async def test_it_opens_one_connection_and_publishes_live_ticks() -> None:
    async with Harness() as h:
        await until(h.server.subscribed)
        connection = h.server.connections[0]
        sent = connection.tick("R_50", 81.61)
        tick = await h.next_tick()
        connection.tick("R_100", 503.26, pip_size=2)
        await h.next_tick()

        assert tick == Tick(
            symbol="R_50",
            quote=81.61,
            bid=sent["bid"],
            ask=sent["ask"],
            epoch=sent["epoch"],
            pip_size=4,
            source="live",
        )
        assert h.prices.latest("R_50") == tick
        assert h.prices.latest("R_100") is not None
        assert h.server.urls == [PUBLIC_WS_URL]
        assert h.client.symbols == PREFERRED
        assert connection.sent == [
            {"active_symbols": "brief", "req_id": 1},
            {"ticks": ["R_50", "R_75", "R_100"], "subscribe": 1, "req_id": 2},
        ]


@pytest.mark.anyio
async def test_it_subscribes_only_to_symbols_that_are_open_right_now() -> None:
    server = FakeDeriv(
        [symbol_entry("R_50", is_open=False), symbol_entry("R_75"), symbol_entry("1HZ100V")]
    )
    async with Harness(server) as h:
        await until(h.server.subscribed)

        assert server.connections[0].subscribed == ["R_75", "1HZ100V"]
        assert h.client.symbols == ("R_75", "1HZ100V")


@pytest.mark.anyio
async def test_ticks_for_symbols_it_did_not_ask_for_are_dropped() -> None:
    async with Harness() as h:
        await until(h.server.subscribed)
        h.server.connections[0].tick("SOMETHING_ELSE", 1.0)
        h.server.connections[0].tick("R_75", 2.0)

        assert (await h.next_tick()).symbol == "R_75"
        assert h.prices.symbols() == ["R_75"]


@pytest.mark.anyio
async def test_a_dropped_connection_is_replaced_and_ticks_resume() -> None:
    async with Harness() as h:
        await until(h.server.subscribed)
        h.server.connections[0].tick("R_50", 81.61)
        await h.next_tick()

        h.server.connections[0].drop()
        await until(lambda: h.server.subscribed(2))
        h.server.connections[1].tick("R_50", 81.70)

        assert (await h.next_tick()).quote == 81.70
        assert h.server.connections[0].closed
        assert len(h.server.connections) == 2
        assert h.delays == [pytest.approx(0.75, abs=0.25)]  # first retry: between 0.5 and 1 s


@pytest.mark.anyio
async def test_while_the_feed_is_unreachable_it_retries_with_growing_waits() -> None:
    server = FakeDeriv()
    server.refusing = True
    async with Harness(server, backoff_base_s=1.0, backoff_cap_s=8.0) as h:
        await until(lambda: len(h.delays) >= 6)

    ceilings = [1, 2, 4, 8, 8, 8]
    for delay, ceiling in zip(h.delays, ceilings, strict=False):
        assert ceiling / 2 <= delay <= ceiling
    assert server.connections == []


@pytest.mark.anyio
async def test_the_wait_starts_small_again_after_the_feed_has_worked() -> None:
    server = FakeDeriv()
    server.refusing = True
    async with Harness(server) as h:
        await until(lambda: len(h.delays) >= 4)
        server.refusing = False
        await until(lambda: h.server.subscribed(1))
        server.connections[0].tick("R_50", 81.61)
        await h.next_tick()
        failures_before = len(h.delays)

        server.connections[0].drop()
        await until(lambda: len(h.delays) > failures_before)

        assert h.delays[failures_before - 1] > 2  # it had backed off...
        assert h.delays[failures_before] <= 1  # ...and starts again from the bottom


@pytest.mark.anyio
async def test_a_connection_that_goes_quiet_is_treated_as_dead() -> None:
    async with Harness(stale_after_s=0.05) as h:
        # The server accepts the subscription and then never sends a tick.
        await until(lambda: h.server.subscribed(2))

        assert h.server.connections[0].closed


@pytest.mark.anyio
async def test_an_error_reply_is_logged_and_the_connection_retried(
    caplog: pytest.LogCaptureFixture,
) -> None:
    server = FakeDeriv()
    server.subscribe_error = ("MarketIsClosed", "This market is presently closed.")
    with caplog.at_level(logging.WARNING):
        async with Harness(server) as h:
            await until(lambda: len(server.connections) >= 2)
            server.subscribe_error = None
            await until(lambda: bool(server.latest and server.latest.subscribed))
            server.latest.tick("R_50", 81.61)  # type: ignore[union-attr]
            assert (await h.next_tick()).quote == 81.61

    assert "MarketIsClosed" in caplog.text
    assert server.connections[0].closed


@pytest.mark.anyio
async def test_a_message_that_is_not_json_does_not_kill_the_client() -> None:
    async with Harness() as h:
        await until(h.server.subscribed)
        h.server.connections[0].push("<html>bad gateway</html>")
        await until(lambda: h.server.subscribed(2))
        h.server.connections[1].tick("R_50", 81.61)

        assert (await h.next_tick()).quote == 81.61


@pytest.mark.anyio
async def test_stopping_forgets_the_subscription_and_closes_the_connection() -> None:
    h = Harness()
    async with h:
        await until(h.server.subscribed)
        h.server.connections[0].tick("R_50", 81.61)
        await h.next_tick()

    connection = h.server.connections[0]
    assert connection.sent[-1] == {"forget": SUBSCRIPTION_ID, "req_id": 3}
    assert connection.closed
    assert len(h.server.connections) == 1


@pytest.mark.anyio
async def test_it_reports_when_live_prices_start_and_stop() -> None:
    async with Harness() as h:
        await until(h.server.subscribed)
        assert h.statuses == []  # connected, but no price yet

        h.server.connections[0].tick("R_50", 81.61)
        await h.next_tick()
        assert h.statuses == [True]

        h.server.connections[0].drop()
        await until(lambda: h.server.subscribed(2))
        assert h.statuses == [True, False]

        h.server.connections[1].tick("R_50", 81.70)
        await h.next_tick()
        assert h.statuses == [True, False, True]


@pytest.mark.anyio
async def test_it_only_ever_makes_read_only_market_data_calls() -> None:
    h = Harness()
    async with h:
        await until(h.server.subscribed)
        h.server.connections[0].tick("R_50", 81.61)
        await h.next_tick()
        h.server.connections[0].drop()
        await until(lambda: h.server.subscribed(2))
        h.server.connections[1].tick("R_50", 81.70)
        await h.next_tick()

    calls = {call for connection in h.server.connections for call in connection.calls}
    assert calls == {"active_symbols", "ticks", "forget"}
