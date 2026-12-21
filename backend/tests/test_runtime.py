import asyncio
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.bus import InMemoryBus
from app.bus.topics import EVENTS
from app.config import Settings
from app.domain.events import Event, EventType, Login, new_event
from app.domain.ids import IdGenerator
from app.main import create_app
from app.runtime import Runtime
from app.store import Database, EventStore, TickStore
from app.store.writer import StoreWriter
from tests.fake_deriv import FakeDeriv
from tests.helpers import FakeClock, until


def fast_settings(tmp_path: Path, **overrides: Any) -> Settings:
    """A world that runs a hundred times faster than the demo, so tests do not wait around."""
    values: dict[str, Any] = {
        "frontend_dist": tmp_path / "missing",
        "database_path": tmp_path / "world.db",
        # Memory starts empty; a test that wants the seed passes its own.
        "memory_seed_path": tmp_path / "no-seed.json",
        "seed": 1,
        "traffic_min_eps": 200,
        "traffic_max_eps": 500,
        "tick_interval_s": 0.01,
        "price_feed": "simulated",
        "scenario_random_per_hour": 0,
        # Never a real model in tests, even if a key is set in the shell.
        "gemini_api_key": None,
        # Tests that want replay mode turn it on; the rest keep generated scenarios.
        "replay_enabled": False,
        "daily_investigation_budget": 1_000_000,
        "spare_budget_share": 1.0,
        # A test that lends a key passes its own fake provider.
        "key_attempt_interval_s": 0,
    }
    return Settings(_env_file=None, **{**values, **overrides})


@pytest.mark.anyio
async def test_the_running_world_stores_what_the_simulator_produces(tmp_path: Path) -> None:
    runtime = Runtime(fast_settings(tmp_path))
    await runtime.start()
    try:
        await until(lambda: runtime.writer.events_stored >= 50)
        stored = await runtime.events.query(limit=10_000)
        accounts = await runtime.accounts.count()
    finally:
        await runtime.stop()

    assert len(stored) >= 50
    assert accounts >= 200
    assert {e.account_id for e in stored} <= set(runtime.world.states)
    assert [e.event_id for e in stored] == sorted(e.event_id for e in stored)


@pytest.mark.anyio
async def test_stopping_stores_everything_already_published(tmp_path: Path) -> None:
    settings = fast_settings(tmp_path)
    runtime = Runtime(settings)
    await runtime.start()
    await until(lambda: runtime.writer.events_stored >= 20)
    await runtime.stop()

    reopened = Database(settings.database_path)
    try:
        assert await EventStore(reopened).count() == runtime.writer.events_stored
    finally:
        await reopened.dispose()


@pytest.mark.anyio
async def test_with_the_simulator_off_nothing_is_generated(tmp_path: Path) -> None:
    runtime = Runtime(fast_settings(tmp_path, simulator_enabled=False))
    await runtime.start()
    try:
        await asyncio.sleep(0.1)
        assert await runtime.events.count() == 0
        assert await runtime.accounts.count() == 200
    finally:
        await runtime.stop()


@pytest.mark.anyio
async def test_a_failed_write_is_logged_and_does_not_stall_the_pipeline(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    class FlakyEvents:
        def __init__(self) -> None:
            self.stored: list[Event] = []
            self.calls = 0

        async def append(self, events: list[Event]) -> None:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("disk full")
            self.stored.extend(events)

    bus = InMemoryBus()
    flaky = FlakyEvents()
    writer = StoreWriter(bus, flaky, accounts=None)  # type: ignore[arg-type]
    task = asyncio.create_task(writer.run_events())
    ids = IdGenerator(clock)
    payload = Login(device_fp="dev_fp_8f2a11", ip="10.1.2.3", country="GB")
    events = [new_event(ids, "acc_000001", clock(), payload) for _ in range(3)]

    for event in events:
        await bus.publish(EVENTS, event)
    await until(lambda: len(flaky.stored) == 2)
    task.cancel()

    assert flaky.stored == events[1:]
    assert writer.events_stored == 2
    assert "disk full" in caplog.text


def test_health_reports_the_live_world(tmp_path: Path) -> None:
    with TestClient(create_app(fast_settings(tmp_path))) as client:
        deadline = time.monotonic() + 5
        while True:
            world = client.get("/api/health").json()["world"]
            if world["events_stored"] >= 20:
                break
            assert time.monotonic() < deadline, "no events arrived"
            time.sleep(0.02)

    assert world["accounts"] >= 200
    assert world["price_source"] == "simulated"
    assert sorted(world["symbols"]) == ["R_100", "R_50", "R_75"]
    assert world["ticks_stored"] > 0


@pytest.mark.anyio
async def test_prices_are_stored_while_the_world_runs(tmp_path: Path) -> None:
    runtime = Runtime(fast_settings(tmp_path))
    started = datetime.now(UTC) - timedelta(seconds=5)
    await runtime.start()
    try:
        await until(lambda: runtime.tick_writer.ticks_stored >= 30)
    finally:
        await runtime.stop()

    reopened = Database(runtime.settings.database_path)
    try:
        summary = await TickStore(reopened).summary("R_50", started, started + timedelta(minutes=1))
    finally:
        await reopened.dispose()
    assert summary is not None
    assert summary.sources == ["simulated"]
    assert summary.low <= summary.open <= summary.high


async def stored_trades(runtime: Runtime, at_least: int) -> list[Event]:
    async with asyncio.timeout(5):
        while True:
            trades = await runtime.events.query(types=[EventType.TRADE_OPENED], limit=1_000)
            if len(trades) >= at_least:
                return trades
            await asyncio.sleep(0.01)


@pytest.mark.anyio
async def test_with_the_live_feed_up_trades_are_priced_from_live_ticks(tmp_path: Path) -> None:
    server = FakeDeriv()
    runtime = Runtime(fast_settings(tmp_path, price_feed="auto"), connect=server.connect)
    await runtime.start()
    try:
        assert runtime.status().price_source is None
        await until(server.subscribed)
        server.connections[0].tick("R_50", 81.61)
        await until(lambda: runtime.status().price_source == "live")
        trades = await stored_trades(runtime, at_least=5)
        status = runtime.status()
    finally:
        await runtime.stop()

    assert status.symbols == ["R_50"]
    assert {(t.data.symbol, t.data.entry_quote) for t in trades} == {("R_50", 81.61)}
    assert len(server.connections) == 1
    assert server.connections[0].calls[-1] == "forget"
    assert server.connections[0].closed


@pytest.mark.anyio
async def test_no_trade_is_opened_until_there_is_a_price(tmp_path: Path) -> None:
    server = FakeDeriv()
    settings = fast_settings(tmp_path, price_feed="auto", feed_fallback_after_s=30)
    runtime = Runtime(settings, connect=server.connect)
    await runtime.start()
    try:
        await until(lambda: runtime.writer.events_stored >= 50)
        stored = await runtime.events.query(limit=10_000)
    finally:
        await runtime.stop()

    assert not {e.type for e in stored} & {EventType.TRADE_OPENED, EventType.TRADE_SETTLED}


@pytest.mark.anyio
async def test_with_the_live_feed_unreachable_the_world_runs_on_simulated_prices(
    tmp_path: Path,
) -> None:
    server = FakeDeriv()
    server.refusing = True
    settings = fast_settings(tmp_path, price_feed="auto", feed_fallback_after_s=0.05)
    runtime = Runtime(settings, connect=server.connect)
    await runtime.start()
    try:
        await until(lambda: runtime.status().price_source == "simulated")
        trades = await stored_trades(runtime, at_least=5)
    finally:
        await runtime.stop()

    assert {t.data.symbol for t in trades} <= {"R_50", "R_75", "R_100"}
    assert server.attempts >= 1


def test_symbols_to_follow_come_from_settings(tmp_path: Path) -> None:
    settings = fast_settings(tmp_path, market_symbols=" R_10, 1HZ100V ,,")

    assert settings.symbols == ("R_10", "1HZ100V")


@pytest.mark.anyio
async def test_scenarios_happen_by_themselves_when_switched_on(tmp_path: Path) -> None:
    # About one a second, so the test does not wait: the demo default is a few an hour.
    settings = fast_settings(tmp_path, scenario_random_per_hour=3600, scenario_max_active=9)
    runtime = Runtime(settings)
    await runtime.start()
    try:
        async with asyncio.timeout(5):
            while len(records := await runtime.ground_truth.all()) < 2:
                await asyncio.sleep(0.01)
    finally:
        await runtime.stop()

    assert len(records) >= 2
    assert {r.origin for r in records} == {"random"}
