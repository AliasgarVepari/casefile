import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.bus import InMemoryBus
from app.bus.topics import TICKS
from app.domain.market import PriceSource, Tick
from app.store import Database, TickStore
from app.store.writer import TickWriter
from tests.helpers import until

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
EPOCH0 = int(T0.timestamp())


def tick(second: int, quote: float, *, symbol: str = "R_50", source: PriceSource = "live") -> Tick:
    return Tick(
        symbol=symbol,
        quote=quote,
        bid=quote - 0.01,
        ask=quote + 0.01,
        epoch=EPOCH0 + second,
        pip_size=2,
        source=source,
    )


def at(second: int) -> datetime:
    return T0 + timedelta(seconds=second)


@pytest.fixture
async def store(tmp_path: Path) -> AsyncIterator[TickStore]:
    db = Database(tmp_path / "ticks.db")
    await db.create_schema()
    yield TickStore(db)
    await db.dispose()


async def test_a_window_returns_that_symbols_ticks_oldest_first(store: TickStore) -> None:
    await store.append([tick(2, 102.0), tick(0, 100.0), tick(1, 101.0)])
    await store.append([tick(1, 55.0, symbol="R_100")])

    window = await store.window("R_50", at(0), at(10))

    assert [t.quote for t in window] == [100.0, 101.0, 102.0]
    assert window[0] == tick(0, 100.0)


async def test_a_window_includes_its_start_and_excludes_its_end(store: TickStore) -> None:
    await store.append([tick(s, 100.0 + s) for s in range(5)])

    window = await store.window("R_50", at(1), at(3))

    assert [t.epoch - EPOCH0 for t in window] == [1, 2]


async def test_a_window_can_be_asked_for_in_any_timezone(store: TickStore) -> None:
    await store.append([tick(1, 101.0)])
    same_instant_elsewhere = T0.astimezone(timezone(timedelta(hours=5, minutes=30)))

    assert len(await store.window("R_50", same_instant_elsewhere, at(5))) == 1


async def test_ticks_in_the_same_second_are_all_kept_in_the_order_they_arrived(
    store: TickStore,
) -> None:
    # At a switch between feeds, a live and a simulated tick can share a second. A trade may
    # have been priced from either, so neither can be thrown away.
    await store.append([tick(1, 101.0, source="simulated")])
    await store.append([tick(1, 101.5, source="live"), tick(0, 100.0)])

    window = await store.window("R_50", at(0), at(10))

    assert [(t.quote, t.source) for t in window] == [
        (100.0, "live"),
        (101.0, "simulated"),
        (101.5, "live"),
    ]
    assert await store.count() == 3


async def test_a_summary_describes_what_the_price_did(store: TickStore) -> None:
    await store.append(
        [tick(0, 100.0), tick(1, 104.0), tick(2, 97.0), tick(3, 102.0), tick(9, 500.0)]
    )

    summary = await store.summary("R_50", at(0), at(5))

    assert summary is not None
    assert summary.symbol == "R_50"
    assert (summary.open, summary.close) == (100.0, 102.0)
    assert (summary.high, summary.low) == (104.0, 97.0)
    assert summary.change == 2.0
    assert summary.change_pct == 2.0
    assert summary.tick_count == 4
    assert (summary.first_epoch, summary.last_epoch) == (EPOCH0, EPOCH0 + 3)
    assert summary.sources == ["live"]


async def test_a_summary_says_when_the_window_mixes_live_and_simulated_prices(
    store: TickStore,
) -> None:
    await store.append([tick(0, 100.0), tick(1, 100.5, source="simulated")])

    summary = await store.summary("R_50", at(0), at(5))

    assert summary is not None
    assert summary.sources == ["live", "simulated"]


async def test_there_is_no_summary_for_a_window_without_ticks(store: TickStore) -> None:
    await store.append([tick(0, 100.0)])

    assert await store.summary("R_50", at(100), at(200)) is None
    assert await store.summary("NOPE", at(0), at(5)) is None


async def test_pruning_drops_only_ticks_older_than_the_cutoff(store: TickStore) -> None:
    await store.append([tick(s, 100.0) for s in range(10)])

    removed = await store.prune(before_epoch=EPOCH0 + 7)

    assert removed == 7
    assert [t.epoch - EPOCH0 for t in await store.window("R_50", at(0), at(60))] == [7, 8, 9]


async def test_naive_datetimes_are_refused(store: TickStore) -> None:
    with pytest.raises(ValueError):
        await store.window("R_50", datetime(2026, 1, 1, 12, 0), at(5))


async def test_the_writer_stores_ticks_published_on_the_bus(store: TickStore) -> None:
    bus = InMemoryBus()
    writer = TickWriter(bus, store, retention_s=3600)
    task = asyncio.create_task(writer.run())

    for second in range(3):
        await bus.publish(TICKS, tick(second, 100.0 + second))
    await until(lambda: writer.ticks_stored == 3)
    task.cancel()

    assert [t.quote for t in await store.window("R_50", at(0), at(10))] == [100.0, 101.0, 102.0]


async def test_the_writer_keeps_only_recent_ticks(store: TickStore) -> None:
    bus = InMemoryBus()
    writer = TickWriter(bus, store, retention_s=10, prune_every=5)
    task = asyncio.create_task(writer.run())

    for second in range(40):
        await bus.publish(TICKS, tick(second, 100.0))
    await until(lambda: writer.ticks_stored == 40)
    task.cancel()

    kept = await store.window("R_50", at(0), at(100))
    assert kept[-1].epoch == EPOCH0 + 39
    # The last prune ran at tick 39 (the 40th), keeping the ten seconds before it.
    assert kept[0].epoch == EPOCH0 + 29


async def test_a_failed_tick_write_is_logged_and_the_writer_carries_on(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class FlakyTicks:
        def __init__(self) -> None:
            self.stored: list[Tick] = []
            self.calls = 0

        async def append(self, ticks: list[Tick]) -> None:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("disk full")
            self.stored.extend(ticks)

        async def prune(self, before_epoch: int) -> int:
            return 0

    bus = InMemoryBus()
    flaky = FlakyTicks()
    writer = TickWriter(bus, flaky, retention_s=3600)  # type: ignore[arg-type]
    task = asyncio.create_task(writer.run())

    for second in range(3):
        await bus.publish(TICKS, tick(second, 100.0))
    await until(lambda: len(flaky.stored) == 2)
    task.cancel()

    assert writer.ticks_stored == 2
    assert "disk full" in caplog.text
