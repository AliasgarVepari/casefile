"""Remembers every case that finishes with a case file, and every verdict on one."""

import asyncio
import logging

from app.bus.base import EventBus
from app.bus.topics import CASES
from app.domain.cases import CaseFile
from app.learning.features import Features, flag_features
from app.learning.memory import MemoryRecord, MemoryStore
from app.store import AccountStore, EventStore

logger = logging.getLogger(__name__)

_FINISHED = frozenset({"awaiting_review", "approved", "rejected"})


class MemoryWriter:
    def __init__(
        self, bus: EventBus, memory: MemoryStore, events: EventStore, accounts: AccountStore
    ) -> None:
        # Lossless: a case missed here would be missing from memory for good.
        self._cases = bus.subscribe(CASES, name="memory")
        self._memory = memory
        self._events = events
        self._accounts = accounts
        self._remembered: set[str] = set()
        self._reviewed: set[str] = set()
        self.handled = 0

    def start(self) -> asyncio.Task[None]:
        return asyncio.create_task(self.run(), name="memory-writer")

    async def run(self) -> None:
        async for case in self._cases:
            try:
                await self.handle(case)
            except Exception:
                logger.exception("could not remember case %s", case.case_id)
            self.handled += 1

    async def handle(self, case: CaseFile) -> None:
        if case.report is None or case.status not in _FINISHED:
            return
        if case.case_id not in self._remembered:
            features = await flag_features(case.flag, self._events, self._accounts)
            await self._memory.save(record_of(case, features))
            self._remembered.add(case.case_id)
        if case.review is not None and case.case_id not in self._reviewed:
            await self._memory.review(
                case.case_id,
                case.review.decision,
                case.review.reason,
                reviewer="person",
                at=case.review.reviewed_at,
            )
            self._reviewed.add(case.case_id)


def record_of(case: CaseFile, features: Features) -> MemoryRecord:
    """What memory keeps of a finished case, before any verdict."""
    assert case.report is not None
    report = case.report
    return MemoryRecord(
        case_id=case.case_id,
        rule_id=case.flag.rule_id,
        severity=case.flag.severity,
        flag_reason=case.flag.reason,
        features=features,
        typology=report.typology,
        recommended_action=report.recommended_action,
        confidence=report.confidence,
        model=case.model,
        playbooks=dict(case.playbooks),
        investigated_at=case.finished_at or case.updated_at,
    )
