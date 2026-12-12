"""The investigation queue: one case file per flag; high and medium investigated on arrival."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from app.agent.llm.base import Item, LLMClient, ModelTurn, ToolSpec
from app.agent.llm.fake import ScriptedLLM
from app.agent.loop import Investigator
from app.bus import InMemoryBus
from app.bus.topics import CASES, FLAGS
from app.cases.queue import AgentOff, CaseNotFound, CaseNotQueued, InvestigationQueue, QueueConfig
from app.domain.cases import CaseFile, CaseStatus
from app.domain.events import DepositAttempt, WithdrawalRequested, new_event
from app.domain.flags import Flag, Severity
from app.domain.ids import IdGenerator
from app.store import CaseStore, Database, EventStore
from tests.agent_support import T0, Story, build_story, honest
from tests.helpers import FakeClock

pytestmark = pytest.mark.anyio


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(tmp_path / "test.db")
    await database.create_schema()
    yield database
    await database.dispose()


@pytest.fixture
async def story(db: Database, clock: FakeClock) -> Story:
    return await build_story(db, IdGenerator(clock))


class Harness:
    def __init__(self, db: Database, story: Story, clock: FakeClock) -> None:
        self.db = db
        self.bus = InMemoryBus()
        self.cases = CaseStore(db)
        self.story = story
        self.clock = clock
        self.ids = IdGenerator(clock)
        self.queue: InvestigationQueue | None = None
        self.task: asyncio.Task[None] | None = None

    def start(self, llm: LLMClient | None | str = "honest", **config: Any) -> InvestigationQueue:
        """Start the queue with this model, the honest scripted one by default, or none."""
        if llm == "honest":
            llm = ScriptedLLM(honest)
        investigator = None
        if llm is not None:
            assert not isinstance(llm, str)
            investigator = Investigator(llm, self.story.tools, self.story.validator)
        self.queue = InvestigationQueue(
            self.bus,
            self.cases,
            self.story.events,
            self.ids,
            investigator,
            QueueConfig(**config),
            clock=self.clock,
        )
        self.task = asyncio.create_task(self.queue.run())
        return self.queue

    def flag(self, number: int, severity: Severity = Severity.HIGH, **changes: Any) -> Flag:
        return self.story.flag.model_copy(
            update={"flag_id": f"flg_{number}", "severity": severity, **changes}
        )

    async def publish(self, *flags: Flag) -> None:
        for flag in flags:
            await self.bus.publish(FLAGS, flag)

    async def case(self, flag_id: str, *statuses: CaseStatus) -> CaseFile:
        """Wait until the flag's case is in one of these statuses."""
        async with asyncio.timeout(5):
            while True:
                case = await self.cases.for_flag(flag_id)
                if case is not None and (not statuses or case.status in statuses):
                    return case
                await asyncio.sleep(0.01)

    async def stop(self) -> None:
        await self.bus.close()
        if self.task is not None:
            await asyncio.wait_for(self.task, 5)


@pytest.fixture
async def harness(db: Database, story: Story, clock: FakeClock) -> AsyncIterator[Harness]:
    h = Harness(db, story, clock)
    yield h
    await h.stop()


class GatedLLM(ScriptedLLM):
    """Honest, but every turn waits for the gate. Counts investigations running at once."""

    def __init__(self) -> None:
        super().__init__(honest)
        self.gate = asyncio.Event()
        self.waiting = 0
        self.most_waiting = 0
        self.flags_seen: list[str] = []

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        if len(history) == 1:
            self.flags_seen.append(history[0].text)  # type: ignore[union-attr]
        self.waiting += 1
        self.most_waiting = max(self.most_waiting, self.waiting)
        try:
            await self.gate.wait()
        finally:
            self.waiting -= 1
        return await super().next_turn(system, history, tools)


async def test_a_high_flag_is_investigated_on_arrival(harness: Harness) -> None:
    harness.start()

    await harness.publish(harness.flag(1))
    case = await harness.case("flg_1", "awaiting_review")

    assert case.mode == "scripted"
    assert case.model == "scripted-model"
    assert case.report is not None
    assert case.report.recommended_action == "hold_withdrawal"
    assert case.trace
    assert case.flag.flag_id == "flg_1"


async def test_a_medium_flag_is_investigated_on_arrival(harness: Harness) -> None:
    harness.start()

    await harness.publish(harness.flag(1, Severity.MEDIUM))

    await harness.case("flg_1", "awaiting_review")


async def test_a_low_flag_waits_until_someone_asks(harness: Harness) -> None:
    queue = harness.start()

    await harness.publish(harness.flag(1, Severity.LOW))
    case = await harness.case("flg_1", "queued")
    await asyncio.sleep(0.1)
    assert (await harness.case("flg_1")).status == "queued"

    requested = await queue.request(case.case_id)
    assert requested.status == "queued"
    done = await harness.case("flg_1", "awaiting_review")
    assert done.report is not None
    assert done.report.typology == "no_fraud_found"


async def test_asking_for_a_case_that_is_not_queued_is_refused(harness: Harness) -> None:
    queue = harness.start()
    await harness.publish(harness.flag(1))
    case = await harness.case("flg_1", "awaiting_review")

    with pytest.raises(CaseNotQueued):
        await queue.request(case.case_id)
    with pytest.raises(CaseNotFound):
        await queue.request("case_404")


async def test_without_a_model_cases_wait_and_requests_are_refused(harness: Harness) -> None:
    queue = harness.start(llm=None)

    await harness.publish(harness.flag(1))
    case = await harness.case("flg_1", "queued")
    await asyncio.sleep(0.1)

    assert (await harness.case("flg_1")).status == "queued"
    assert queue.agent_mode == "off"
    with pytest.raises(AgentOff):
        await queue.request(case.case_id)


async def test_one_case_per_flag(harness: Harness) -> None:
    harness.start()
    flag = harness.flag(1)

    await harness.publish(flag, flag)
    await harness.case("flg_1", "awaiting_review")

    assert await harness.cases.count() == 1


async def test_at_most_two_investigations_run_at_once(harness: Harness) -> None:
    llm = GatedLLM()
    harness.start(llm)

    await harness.publish(*(harness.flag(n) for n in range(1, 5)))
    for n in (1, 2):
        await harness.case(f"flg_{n}", "investigating")
    await asyncio.sleep(0.1)

    assert llm.waiting == 2
    assert (await harness.case("flg_3")).status == "queued"
    llm.gate.set()
    for n in range(1, 5):
        await harness.case(f"flg_{n}", "awaiting_review")
    assert llm.most_waiting == 2


async def test_high_flags_go_before_medium_ones(harness: Harness) -> None:
    llm = GatedLLM()
    harness.start(llm, concurrency=1)

    # The first occupies the only investigator; the rest wait and are taken by severity.
    await harness.publish(harness.flag(1), harness.flag(2, Severity.MEDIUM), harness.flag(3))
    await harness.case("flg_1", "investigating")
    await harness.case("flg_3", "queued")
    llm.gate.set()
    for n in (1, 2, 3):
        await harness.case(f"flg_{n}", "awaiting_review")

    order = [next(f for f in ("flg_1", "flg_2", "flg_3") if f in text) for text in llm.flags_seen]
    assert order == ["flg_1", "flg_3", "flg_2"]


async def test_a_queued_case_is_superseded_with_its_flag(harness: Harness) -> None:
    harness.start()
    await harness.publish(harness.flag(1, Severity.LOW))
    await harness.case("flg_1", "queued")

    await harness.publish(harness.flag(1, Severity.LOW, status="superseded"))
    case = await harness.case("flg_1", "superseded")

    assert case.flag.status == "superseded"


async def test_a_running_investigation_is_stopped_when_its_flag_is_superseded(
    harness: Harness,
) -> None:
    llm = GatedLLM()
    harness.start(llm)
    await harness.publish(harness.flag(1, Severity.MEDIUM))
    await harness.case("flg_1", "investigating")

    await harness.publish(
        harness.flag(1, Severity.MEDIUM, status="superseded"),
        harness.flag(2, Severity.HIGH, supersedes=["flg_1"]),
    )
    await harness.case("flg_1", "superseded")
    llm.gate.set()
    await harness.case("flg_2", "awaiting_review")

    await asyncio.sleep(0.1)
    assert (await harness.case("flg_1")).status == "superseded"


async def test_a_finished_case_keeps_its_report_when_its_flag_is_superseded(
    harness: Harness,
) -> None:
    harness.start()
    await harness.publish(harness.flag(1, Severity.MEDIUM))
    await harness.case("flg_1", "awaiting_review")

    await harness.publish(harness.flag(1, Severity.MEDIUM, status="superseded"))
    async with asyncio.timeout(5):
        while (await harness.case("flg_1")).flag.status != "superseded":
            await asyncio.sleep(0.01)

    case = await harness.case("flg_1")
    assert case.status == "awaiting_review"
    assert case.report is not None


class Recorder(ScriptedLLM):
    """Honest. Notes how many of the flagged events were stored when it was first asked."""

    def __init__(self, events: EventStore, event_ids: list[str]) -> None:
        super().__init__(honest)
        self.events = events
        self.event_ids = event_ids
        self.found_at_start: int | None = None

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        if self.found_at_start is None:
            self.found_at_start = len(await self.events.get_many(self.event_ids))
        return await super().next_turn(system, history, tools)


async def test_the_investigation_waits_for_the_flagged_events_to_be_stored(
    harness: Harness, story: Story, clock: FakeClock
) -> None:
    # Detection can raise a flag before the event store has written its events.
    ids = IdGenerator(clock)
    later = [
        new_event(
            ids,
            "acc_a",
            T0 + timedelta(seconds=60),
            DepositAttempt(amount=90, method="card", instrument_fp="card_fp_a", status="succeeded"),
        ),
        new_event(
            ids,
            "acc_a",
            T0 + timedelta(seconds=70),
            WithdrawalRequested(amount=85, method="ewallet", destination_fp="ewallet_fp_9"),
        ),
    ]
    event_ids = [event.event_id for event in later]
    llm = Recorder(story.events, event_ids)
    harness.start(llm)

    await harness.publish(harness.flag(1, triggering_event_ids=event_ids))
    await asyncio.sleep(0.2)
    assert (await harness.case("flg_1")).status == "investigating"
    await story.events.append(later)
    await harness.case("flg_1", "awaiting_review")

    assert llm.found_at_start == 2


class Broken(ScriptedLLM):
    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        raise RuntimeError("bug")


async def test_an_unexpected_error_leaves_the_case_for_a_human(harness: Harness) -> None:
    harness.start(Broken([]))

    await harness.publish(harness.flag(1))
    case = await harness.case("flg_1", "needs_manual")

    assert case.errors == ["internal error (RuntimeError)"]


async def test_counts_by_status(harness: Harness) -> None:
    queue = harness.start()
    await harness.publish(harness.flag(1), harness.flag(2, Severity.LOW))
    await harness.case("flg_1", "awaiting_review")
    await harness.case("flg_2", "queued")

    assert queue.counts() == {"awaiting_review": 1, "queued": 1}


async def test_every_change_to_a_case_is_published(harness: Harness) -> None:
    watcher = harness.bus.subscribe(CASES, name="browser", lossy=True)
    harness.start()

    await harness.publish(harness.flag(1))
    await harness.case("flg_1", "awaiting_review")

    seen = []
    async with asyncio.timeout(5):
        async for case in watcher:
            seen.append(case.status)
            if case.status == "awaiting_review":
                break
    assert seen == ["queued", "investigating", "awaiting_review"]
    assert case.report is not None
