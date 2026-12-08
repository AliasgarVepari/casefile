import asyncio
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.bus import InMemoryBus
from app.bus.topics import EVENTS
from app.config import Settings
from app.domain.events import Event, Login, new_event
from app.domain.ids import IdGenerator
from app.main import create_app
from app.runtime import Runtime
from app.store import Database, EventStore
from app.store.writer import StoreWriter
from tests.helpers import FakeClock


def fast_settings(tmp_path: Path, **overrides: Any) -> Settings:
    """A world that runs a hundred times faster than the demo, so tests do not wait around."""
    values: dict[str, Any] = {
        "frontend_dist": tmp_path / "missing",
        "database_path": tmp_path / "world.db",
        "seed": 1,
        "traffic_min_eps": 200,
        "traffic_max_eps": 500,
        "tick_interval_s": 0.01,
    }
    return Settings(_env_file=None, **{**values, **overrides})


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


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
