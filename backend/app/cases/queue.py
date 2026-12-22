"""Turns flags into case files and decides which ones get investigated, and when.

`Agents` (app.cases.agents) decides who investigates: a replay of a recorded run when one fits
the flag, otherwise the live model within the day's budget. High and medium flags are
investigated as they arrive; low ones wait for a visitor unless a recording fits them or there
is spare budget. At most `concurrency` investigations run at once; requests from a visitor go
first, then by severity, then oldest first. When a flag is superseded, its case stops if it has
not finished; a finished case keeps its report.

A replay that turns out not to fit the case (`NotRecorded`) is done again live if the live
model is available; otherwise the case needs a person.
"""

import asyncio
import itertools
import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.agent.llm.base import NotRecorded
from app.agent.loop import Investigator, Outcome
from app.bus.base import EventBus
from app.bus.topics import CASES, FLAGS
from app.cases.agents import AgentMode, Agents
from app.domain.cases import CaseFile, CaseStatus
from app.domain.clock import Clock, utcnow
from app.domain.flags import Flag
from app.domain.ids import IdGenerator
from app.store import CaseStore, EventStore

logger = logging.getLogger(__name__)

UNFINISHED: frozenset[CaseStatus] = frozenset({"queued", "investigating"})
__all__ = ["AgentMode", "AgentOff", "CaseNotFound", "CaseNotQueued", "InvestigationQueue"]


class CaseNotFound(Exception):
    pass


class CaseNotQueued(Exception):
    pass


class AgentOff(Exception):
    """Nobody can investigate this case now: no recording fits it and the live model is not
    available. The message says why."""


@dataclass(frozen=True)
class QueueConfig:
    concurrency: int = 2
    # How long to wait for the flagged events to reach the event store.
    events_wait_s: float = 5.0


class InvestigationQueue:
    def __init__(
        self,
        bus: EventBus,
        cases: CaseStore,
        events: EventStore,
        ids: IdGenerator,
        agents: Agents | Investigator | None,
        config: QueueConfig | None = None,
        *,
        clock: Clock = utcnow,
    ) -> None:
        self._bus = bus
        self._cases = cases
        self._events = events
        self._ids = ids
        # A lone investigator (tests) has no budget and leaves low flags for a visitor.
        self._agents = agents if isinstance(agents, Agents) else Agents.only(agents)
        self._config = config or QueueConfig()
        self._clock = clock
        self._flags = bus.subscribe(FLAGS, name="investigations")
        self._pending: asyncio.PriorityQueue[tuple[int, int, str]] = asyncio.PriorityQueue()
        self._order = itertools.count()
        self._status: dict[str, CaseStatus] = {}
        self._by_flag: dict[str, str] = {}
        self._running: dict[str, asyncio.Task[None]] = {}
        # Every change re-reads the case under this lock, so a review, a flag update and an
        # investigation's result never overwrite one another.
        self._lock = asyncio.Lock()

    @property
    def agents(self) -> Agents:
        return self._agents

    @property
    def agent_mode(self) -> AgentMode:
        return self._agents.mode

    @property
    def model(self) -> str | None:
        return self._agents.model

    def counts(self) -> dict[str, int]:
        return dict(Counter(self._status.values()))

    async def run(self) -> None:
        """Consume flags until the bus closes, then stop every investigation."""
        workers = []
        if self._agents.any:
            workers = [
                asyncio.create_task(self._work(), name=f"investigator-{n}")
                for n in range(self._config.concurrency)
            ]
        try:
            async for flag in self._flags:
                try:
                    await self.handle(flag)
                except Exception:
                    logger.exception("could not queue flag %s", flag.flag_id)
        finally:
            tasks = [*workers, *self._running.values()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def handle(self, flag: Flag) -> None:
        case_id = self._by_flag.get(flag.flag_id)
        if case_id is not None:
            await self._flag_changed(case_id, flag)
        elif flag.status == "open":
            await self._open(flag)

    async def request(self, case_id: str) -> CaseFile:
        """A visitor asks for a case to be investigated now. It goes to the front."""
        case = await self._cases.get(case_id)
        if case is None:
            raise CaseNotFound(case_id)
        if not self._agents.can_investigate(case.flag):
            raise AgentOff(self._agents.why_not_live() or "nobody can investigate it now")
        if case.status != "queued":
            raise CaseNotQueued(case.status)
        self._enqueue(case, first=True)
        return case

    async def _open(self, flag: Flag) -> None:
        now = self._clock()
        case = CaseFile(
            case_id=self._ids.new("case"),
            flag=flag,
            status="queued",
            created_at=now,
            updated_at=now,
        )
        self._by_flag[flag.flag_id] = case.case_id
        await self._save(case)
        if self._agents.automatic(flag):
            self._enqueue(case)

    async def _flag_changed(self, case_id: str, flag: Flag) -> None:
        changes: dict[str, Any] = {"flag": flag}
        if flag.status == "superseded" and self._status.get(case_id) in UNFINISHED:
            task = self._running.get(case_id)
            if task is not None:
                task.cancel()
            changes["status"] = "superseded"
        await self._update(case_id, **changes)

    def _enqueue(self, case: CaseFile, *, first: bool = False) -> None:
        rank = -1 if first else -case.flag.severity.rank
        self._pending.put_nowait((rank, next(self._order), case.case_id))

    async def modify(
        self, case_id: str, change: Callable[[CaseFile], Awaitable[dict[str, Any]]]
    ) -> CaseFile:
        """Apply `change` to the stored case and save the result. `change` may raise to
        refuse; nothing is saved then."""
        async with self._lock:
            case = await self._cases.get(case_id)
            if case is None:
                raise CaseNotFound(case_id)
            changes = await change(case)
            updated = case.model_copy(update={**changes, "updated_at": self._clock()})
            await self._save(updated)
            return updated

    async def _update(self, case_id: str, **changes: Any) -> CaseFile:
        async def fixed(_: CaseFile) -> dict[str, Any]:
            return changes

        return await self.modify(case_id, fixed)

    async def _save(self, case: CaseFile) -> None:
        """Store the case and tell the browsers. Every change goes through here."""
        self._status[case.case_id] = case.status
        await self._cases.save(case)
        await self._bus.publish(CASES, case)

    async def _work(self) -> None:
        while True:
            _, _, case_id = await self._pending.get()
            if self._status.get(case_id) != "queued":
                continue  # asked for twice, or superseded while waiting
            case = await self._cases.get(case_id)
            if case is None:
                continue
            investigator = self._agents.choose(case.flag)
            if investigator is None:
                continue  # no recording fits and the live model is not available: it waits
            llm = investigator.llm
            try:
                case = await self._update(
                    case_id, status="investigating", mode=llm.mode, model=llm.model
                )
            except CaseNotFound:
                continue
            task = asyncio.create_task(
                self._investigate(case, investigator), name=f"investigate-{case_id}"
            )
            self._running[case_id] = task
            try:
                # Not `await task`: a cancelled investigation must not stop this worker.
                await asyncio.wait([task])
            finally:
                self._running.pop(case_id, None)

    async def _investigate(self, case: CaseFile, investigator: Investigator) -> None:
        await self._wait_for_events(case.flag.triggering_event_ids)
        try:
            try:
                outcome = await investigator.investigate(case.flag)
            except NotRecorded as error:
                outcome = await self._live_instead(case, error)
        except Exception as error:
            logger.exception("investigation of %s failed", case.case_id)
            outcome = Outcome("needs_manual", errors=[f"internal error ({type(error).__name__})"])
        if outcome.status == "rate_limited" and investigator is self._agents.live:
            self._agents.pause()
        await self._update(
            case.case_id,
            status=outcome.status,
            report=outcome.report,
            errors=outcome.errors,
            trace=outcome.trace,
            playbooks=outcome.playbooks,
            finished_at=self._clock(),
        )

    async def _live_instead(self, case: CaseFile, why: NotRecorded) -> Outcome:
        """A replay did not fit: investigate live if possible, else hand it to a person."""
        logger.warning("recorded run does not fit %s: %s", case.case_id, why)
        live = self._agents.take_live()
        if live is None:
            reason = self._agents.why_not_live() or "the live model is not available"
            return Outcome(
                "needs_manual",
                errors=[f"no recorded run fits this case, and {reason}"],
            )
        await self._update(case.case_id, mode=live.llm.mode, model=live.llm.model)
        outcome = await live.investigate(case.flag)
        if outcome.status == "rate_limited" and live is self._agents.live:
            self._agents.pause()
        return outcome

    async def _wait_for_events(self, event_ids: list[str]) -> None:
        wanted = set(event_ids)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._config.events_wait_s
        while loop.time() < deadline:
            stored = {event.event_id for event in await self._events.get_many(wanted)}
            if stored >= wanted:
                return
            await asyncio.sleep(0.05)
        # Investigate anyway: the validator rejects anything citing a missing event.
        logger.warning("flagged events still missing after %.0f s", self._config.events_wait_s)
