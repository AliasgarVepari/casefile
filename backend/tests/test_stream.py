"""The browser stream: server-sent events carrying events, ticks, flags, cases and status."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pydantic import BaseModel

from app.api.stream import StreamLimit, sse_messages
from app.bus import InMemoryBus
from app.bus.topics import CASES, EVENTS, FLAGS, TICKS
from app.domain.events import Login, new_event
from app.domain.ids import IdGenerator
from app.domain.market import Tick
from tests.agent_support import T0
from tests.helpers import FakeClock

pytestmark = pytest.mark.anyio


class Status(BaseModel):
    events_per_second: float = 2.5


def parse(message: str) -> tuple[str, dict[str, Any]]:
    kind_line, data_line, blank = message.split("\n", 2)
    assert kind_line.startswith("event: ")
    assert data_line.startswith("data: ")
    assert blank == "\n"
    return kind_line.removeprefix("event: "), json.loads(data_line.removeprefix("data: "))


async def take(stream: AsyncIterator[str], kind: str) -> dict[str, Any]:
    async with asyncio.timeout(2):
        async for message in stream:
            got, data = parse(message)
            if got == kind:
                return data
    raise AssertionError("stream ended")


async def test_status_comes_first_then_everything_published(clock: FakeClock) -> None:
    bus = InMemoryBus()
    stream = sse_messages(bus, Status, status_every_s=60)

    first = parse(await anext(stream))
    assert first == ("status", {"events_per_second": 2.5})

    event = new_event(IdGenerator(clock), "acc_a", T0, Login(device_fp="d", ip="i", country="GB"))
    tick = Tick(symbol="R_50", quote=1.0, bid=1.0, ask=1.0, epoch=1, pip_size=2, source="live")
    await bus.publish(EVENTS, event)
    await bus.publish(TICKS, tick)

    assert (await take(stream, "event"))["event_id"] == event.event_id
    assert (await take(stream, "tick"))["source"] == "live"
    await stream.aclose()


async def test_flags_and_cases_are_streamed_too() -> None:
    from tests.test_case_store import case

    bus = InMemoryBus()
    stream = sse_messages(bus, Status, status_every_s=60)
    await anext(stream)

    one = case(1)
    await bus.publish(FLAGS, one.flag)
    await bus.publish(CASES, one)

    assert (await take(stream, "flag"))["flag_id"] == "flg_1"
    streamed = await take(stream, "case")
    assert streamed["case_id"] == "case_1"
    assert streamed["flag_id"] == "flg_1"
    await stream.aclose()


async def test_a_quiet_stream_carries_status_and_cases_only(clock: FakeClock) -> None:
    """The console's stream: it holds the visitor's key and hears when the world ends, without
    the traffic of events and prices it does not show."""
    from tests.test_case_store import case

    bus = InMemoryBus()
    stream = sse_messages(bus, Status, status_every_s=60, kinds=("case",))
    assert parse(await anext(stream))[0] == "status"
    assert bus.subscribers(EVENTS) == 0
    assert bus.subscribers(TICKS) == 0

    one = case(1)
    await bus.publish(CASES, one)
    assert (await take(stream, "case"))["case_id"] == "case_1"

    await bus.close()
    async with asyncio.timeout(2):
        assert parse(await anext(stream))[0] == "reset"


async def test_status_repeats() -> None:
    stream = sse_messages(InMemoryBus(), Status, status_every_s=0.05)

    for _ in range(3):
        assert parse(await anext(stream))[0] == "status"
    await stream.aclose()


async def test_closing_the_stream_unsubscribes() -> None:
    bus = InMemoryBus()
    stream = sse_messages(bus, Status, status_every_s=60)
    await anext(stream)
    assert bus.subscribers(EVENTS) == 1

    await stream.aclose()

    assert all(bus.subscribers(topic) == 0 for topic in (EVENTS, TICKS, FLAGS, CASES))


async def test_a_slow_browser_loses_old_messages_and_never_blocks_the_publisher(
    clock: FakeClock,
) -> None:
    bus = InMemoryBus()
    stream = sse_messages(bus, Status, status_every_s=60, max_queue=5)
    await anext(stream)
    ids = IdGenerator(clock)

    async with asyncio.timeout(2):  # would hang if the browser held up the simulator
        for _ in range(100):
            event = new_event(ids, "acc_a", T0, Login(device_fp="d", ip="i", country="GB"))
            await bus.publish(EVENTS, event)

    assert (await take(stream, "event"))["event_id"] != ""
    await stream.aclose()


def test_the_number_of_streams_is_capped() -> None:
    limit = StreamLimit(2)

    assert limit.acquire() and limit.acquire()
    assert not limit.acquire()
    limit.release()
    assert limit.acquire()
