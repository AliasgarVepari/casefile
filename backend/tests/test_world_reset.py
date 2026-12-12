"""World reset (M8): the world starts again every few hours, or sooner when the database grows
past its limit. The page is told, and things that outlive a world (the daily budget, the
metrics) carry over."""

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.api.stream import sse_messages
from app.bus import InMemoryBus
from app.cases.agents import DailyBudget
from app.metrics import Metrics
from app.runtime import Runtime
from app.world_reset import WorldKeeper
from tests.test_runtime import fast_settings
from tests.test_stream import Status, parse

pytestmark = pytest.mark.anyio


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


class State:
    runtime: Any = None


def keeper(tmp_path: Path, clock: Clock, **overrides: Any) -> tuple[WorldKeeper, State]:
    settings = fast_settings(tmp_path, simulator_enabled=False, **overrides)
    budget, metrics = DailyBudget(5), Metrics()
    state = State()

    def make() -> Runtime:
        return Runtime(settings, metrics=metrics, budget=budget)

    return WorldKeeper(state, make, settings, now=clock), state


async def test_the_world_is_replaced_once_it_is_old_enough(tmp_path: Path) -> None:
    clock = Clock()
    world, state = keeper(tmp_path, clock, world_reset_every_s=3600, world_reset_db_mb=1000)
    await world.start()
    try:
        first = state.runtime
        clock.now += 3599
        assert await world.check() is None
        assert state.runtime is first

        clock.now += 1
        reason = await world.check()

        assert reason == "the world resets every 1 hour"
        assert state.runtime is not first
        assert first.ended_because == reason
        # What outlives a world carries over.
        assert state.runtime.budget is first.budget
        assert state.runtime.metrics is first.metrics
        assert world.resets == 1
        # The new world is running and its clock starts again.
        assert await state.runtime.accounts.count() > 0
        clock.now += 3599
        assert await world.check() is None
    finally:
        await world.stop()


async def test_the_world_is_replaced_when_the_database_grows_too_big(tmp_path: Path) -> None:
    clock = Clock()
    world, state = keeper(tmp_path, clock, world_reset_every_s=0, world_reset_db_mb=0.001)
    await world.start()
    try:
        first = state.runtime

        reason = await world.check()

        assert reason is not None and reason.startswith("the database passed 0.001 MB")
        assert state.runtime is not first
    finally:
        await world.stop()


async def test_with_both_limits_off_the_world_is_never_replaced(tmp_path: Path) -> None:
    clock = Clock()
    world, state = keeper(tmp_path, clock, world_reset_every_s=0, world_reset_db_mb=0)
    await world.start()
    try:
        clock.now += 10**9
        assert await world.check() is None
    finally:
        await world.stop()


async def test_the_page_is_told_when_its_world_ends() -> None:
    bus = InMemoryBus()
    reason = "the world resets every 6 hours"
    stream = sse_messages(bus, Status, status_every_s=60, ended=lambda: reason)
    await anext(stream)

    await bus.close()

    async with asyncio.timeout(2):
        rest = [parse(message) async for message in stream]
    assert rest == [("reset", {"reason": reason})]


def test_the_app_keeps_serving_after_a_reset_and_counts_it(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app(fast_settings(tmp_path, simulator_enabled=False))
    with TestClient(app) as client:
        first = app.state.runtime
        limit = app.state.inject_limit

        client.portal.call(app.state.world.reset, "a test reset")

        assert app.state.runtime is not first
        assert app.state.inject_limit is limit
        assert client.get("/api/health").json()["world"] is not None
        assert "casefile_world_resets_total 1.0" in client.get("/metrics").text
