"""The per-minute request limit, kept on our side so the free tier's limit is not hit."""

import pytest

from app.agent.llm.base import RateLimited
from app.agent.llm.fake import ScriptedLLM, say
from app.agent.llm.throttle import Throttled

pytestmark = pytest.mark.anyio


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


async def test_requests_within_the_limit_go_straight_through() -> None:
    time = FakeTime()
    llm = Throttled(ScriptedLLM([say("a"), say("b")]), per_minute=2, now=time, sleep=time.sleep)

    await llm.next_turn("", [], [])
    await llm.next_turn("", [], [])

    assert time.slept == []


async def test_a_request_over_the_limit_waits_for_the_window_to_move() -> None:
    time = FakeTime()
    inner = ScriptedLLM([say("a"), say("b"), say("c")])
    llm = Throttled(inner, per_minute=2, now=time, sleep=time.sleep, max_wait_s=60)

    await llm.next_turn("", [], [])
    time.now = 10
    await llm.next_turn("", [], [])
    time.now = 20
    await llm.next_turn("", [], [])

    # The third request may start once the first is a minute old.
    assert time.slept == [40]
    assert len(inner.requests) == 3


async def test_a_wait_longer_than_allowed_is_refused_as_rate_limited() -> None:
    time = FakeTime()
    inner = ScriptedLLM([say("a"), say("b")])
    llm = Throttled(inner, per_minute=1, now=time, sleep=time.sleep, max_wait_s=15)

    await llm.next_turn("", [], [])
    with pytest.raises(RateLimited, match="per minute"):
        await llm.next_turn("", [], [])

    assert time.slept == []
    assert len(inner.requests) == 1


async def test_the_throttle_keeps_the_model_name_and_mode() -> None:
    llm = Throttled(ScriptedLLM([], model="m"), per_minute=5)

    assert (llm.model, llm.mode) == ("m", "scripted")
