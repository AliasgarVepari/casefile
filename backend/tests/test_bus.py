import asyncio

import pytest

from app.bus import InMemoryBus, Topic

pytestmark = pytest.mark.anyio

NUMBERS: Topic[int] = Topic("numbers")
WORDS: Topic[str] = Topic("words")


async def take[T](subscription, count: int) -> list[T]:
    return [await asyncio.wait_for(anext(subscription), 1) for _ in range(count)]


async def test_every_subscriber_gets_every_message_in_order() -> None:
    bus = InMemoryBus()
    first = bus.subscribe(NUMBERS, name="first")
    second = bus.subscribe(NUMBERS, name="second")

    for n in (1, 2, 3):
        await bus.publish(NUMBERS, n)

    assert await take(first, 3) == [1, 2, 3]
    assert await take(second, 3) == [1, 2, 3]


async def test_topics_are_separate() -> None:
    bus = InMemoryBus()
    numbers = bus.subscribe(NUMBERS, name="numbers")
    words = bus.subscribe(WORDS, name="words")

    await bus.publish(WORDS, "hello")
    await bus.publish(NUMBERS, 1)

    assert await take(numbers, 1) == [1]
    assert await take(words, 1) == ["hello"]


async def test_publishing_with_no_subscribers_is_fine() -> None:
    await InMemoryBus().publish(NUMBERS, 1)


async def test_a_lossless_subscriber_slows_the_publisher_down_instead_of_losing_messages() -> None:
    bus = InMemoryBus()
    slow = bus.subscribe(NUMBERS, name="slow", max_queue=1)

    await bus.publish(NUMBERS, 1)
    blocked = asyncio.create_task(bus.publish(NUMBERS, 2))
    await asyncio.sleep(0.01)
    assert not blocked.done()

    assert await take(slow, 1) == [1]
    await asyncio.wait_for(blocked, 1)
    assert await take(slow, 1) == [2]
    assert slow.dropped == 0


async def test_a_lossy_subscriber_never_blocks_and_drops_the_oldest() -> None:
    bus = InMemoryBus()
    browser = bus.subscribe(NUMBERS, name="browser", lossy=True, max_queue=2)

    for n in range(5):
        await asyncio.wait_for(bus.publish(NUMBERS, n), 1)

    assert browser.dropped == 3
    assert await take(browser, 2) == [3, 4]


async def test_closing_a_subscription_delivers_what_is_queued_then_stops() -> None:
    bus = InMemoryBus()
    sub = bus.subscribe(NUMBERS, name="sub")

    await bus.publish(NUMBERS, 1)
    sub.close()
    await bus.publish(NUMBERS, 2)

    assert [n async for n in sub] == [1]


async def test_closing_wakes_a_waiting_consumer() -> None:
    bus = InMemoryBus()
    sub = bus.subscribe(NUMBERS, name="sub")

    async def consume() -> list[int]:
        return [n async for n in sub]

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0.01)
    sub.close()

    assert await asyncio.wait_for(consumer, 1) == []


async def test_closing_the_bus_ends_every_subscription() -> None:
    bus = InMemoryBus()
    numbers = bus.subscribe(NUMBERS, name="numbers")
    words = bus.subscribe(WORDS, name="words")

    await bus.close()

    assert [n async for n in numbers] == []
    assert [w async for w in words] == []
