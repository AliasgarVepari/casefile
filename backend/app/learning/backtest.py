"""Backtests (docs/design.md, section 7): replay the collected data through the detector as it
is and as a proposed change would make it, and count the difference. Code does every count; the
AI's own figures are never shown as statistics.

Whether a flagged group was fraud is known only where a case on the same accounts was decided:
by a person (approving agrees with the investigator, rejecting disagrees) or by the
investigator alone. Everything else is counted as never investigated. Fraud no rule flags is
never investigated, so a new rule's matches are mostly of that kind.
"""

import asyncio
import random
import time
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.detection.config import DetectionConfig
from app.detection.data_rules import ActiveRule
from app.detection.detector import Detector
from app.detection.language import RuleDefinition
from app.domain.flags import Flag
from app.domain.ids import IdGenerator
from app.learning.collected import CaseOutcome, Collected, CollectedData

NEW_RULE_ID = "N9999"  # stands for a proposed rule while it is tested
EXAMPLES = 5
Kind = Literal["new_rule", "edit_rule", "threshold", "switch_off"]


@dataclass(frozen=True)
class Setup:
    """What detection runs: thresholds, data rules, and the rules switched off."""

    config: DetectionConfig
    data_rules: tuple[ActiveRule, ...] = ()
    off: frozenset[str] = frozenset()

    def key(self) -> tuple[object, ...]:
        rules = tuple(
            (r.rule_id, r.version, r.definition.model_dump_json()) for r in self.data_rules
        )
        return (tuple(sorted(vars(self.config).items())), rules, tuple(sorted(self.off)))


class Outcomes(BaseModel):
    """Flagged groups, and what is known of them."""

    groups: int = 0
    accounts: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0
    # A case on the same accounts, decided by a person.
    person_fraud: int = 0
    person_not_fraud: int = 0
    # A case on the same accounts the investigator finished, nobody reviewed.
    ai_fraud: int = 0
    ai_not_fraud: int = 0
    not_investigated: int = 0
    # For a new rule: groups another rule flagged too.
    also_flagged_by_others: int = 0


class Example(BaseModel):
    severity: str
    account_ids: list[str]
    at: datetime
    reason: str
    events: int
    known: str  # person_fraud, person_not_fraud, ai_fraud, ai_not_fraud or not_investigated


class BacktestResult(BaseModel):
    kind: Kind
    rule_id: str
    events: int
    accounts_seen: int
    first_event_at: datetime | None = None
    last_event_at: datetime | None = None
    # After the change, everything the rule flags.
    flagged: Outcomes
    # Groups flagged only after the change, and only before it.
    gained: Outcomes
    lost: Outcomes
    examples_gained: list[Example] = []
    examples_lost: list[Example] = []
    took_s: float
    note: str


@dataclass
class _Replay:
    flags: list[Flag] = field(default_factory=list)


class Backtester:
    def __init__(self, collected: CollectedData) -> None:
        self._collected = collected
        self._lock = asyncio.Lock()
        self._cache: dict[tuple[object, ...], list[Flag]] = {}
        self._cache_seq = -1
        self._data: Collected | None = None
        self._data_at = -1

    async def data(self) -> Collected:
        """The collected data, read again only after something was written since.

        Flags depend on events only, so their cache is kept until the events change."""
        if self._data is None or self._collected.changes != self._data_at:
            self._data_at = self._collected.changes
            self._data = await self._collected.snapshot()
            if self._data.last_seq != self._cache_seq:
                self._cache.clear()
                self._cache_seq = self._data.last_seq
        return self._data

    async def new_rule(self, definition: RuleDefinition, now: Setup) -> BacktestResult:
        rule = ActiveRule(NEW_RULE_ID, 1, definition, "live")
        after = replace(now, data_rules=(*now.data_rules, rule))
        return await self._compare("new_rule", NEW_RULE_ID, now, after)

    async def edit_rule(
        self, rule_id: str, definition: RuleDefinition, now: Setup
    ) -> BacktestResult:
        rules = tuple(
            ActiveRule(r.rule_id, r.version + 1, definition, "live") if r.rule_id == rule_id else r
            for r in now.data_rules
        )
        if not any(r.rule_id == rule_id for r in now.data_rules):
            rules = (*rules, ActiveRule(rule_id, 1, definition, "live"))
        before = replace(
            now,
            data_rules=tuple(
                replace(r, mode="live") if r.rule_id == rule_id else r for r in now.data_rules
            ),
            off=now.off - {rule_id},
        )
        after = replace(now, data_rules=rules, off=now.off - {rule_id})
        return await self._compare("edit_rule", rule_id, before, after)

    async def threshold(
        self, rule_id: str, changes: dict[str, float], now: Setup
    ) -> BacktestResult:
        after = replace(now, config=replace(now.config, **changes), off=now.off - {rule_id})
        before = replace(now, off=now.off - {rule_id})
        return await self._compare("threshold", rule_id, before, after)

    async def switch_off(self, rule_id: str, now: Setup) -> BacktestResult:
        before = replace(
            now,
            off=now.off - {rule_id},
            data_rules=tuple(
                replace(r, mode="live") if r.rule_id == rule_id else r for r in now.data_rules
            ),
        )
        after = replace(before, off=before.off | {rule_id})
        return await self._compare("switch_off", rule_id, before, after)

    async def _compare(
        self, kind: Kind, rule_id: str, before: Setup, after: Setup
    ) -> BacktestResult:
        started = time.perf_counter()
        async with self._lock:
            data = await self.data()
            flags_before = await self._flags(data, before)
            flags_after = await self._flags(data, after)
        mine_before = [f for f in flags_before if f.rule_id == rule_id]
        mine_after = [f for f in flags_after if f.rule_id == rule_id]
        others = [f for f in flags_after if f.rule_id != rule_id]
        gained = [f for f in mine_after if not _overlaps_any(f, mine_before)]
        lost = [f for f in mine_before if not _overlaps_any(f, mine_after)]
        first = data.events[0].occurred_at if data.events else None
        last = data.events[-1].occurred_at if data.events else None
        return BacktestResult(
            kind=kind,
            rule_id=rule_id,
            events=len(data.events),
            accounts_seen=len({e.account_id for e in data.events}),
            first_event_at=first,
            last_event_at=last,
            flagged=_outcomes(mine_after, data.cases, others),
            gained=_outcomes(gained, data.cases, others),
            lost=_outcomes(lost, data.cases, others),
            examples_gained=_examples(gained, data.cases),
            examples_lost=_examples(lost, data.cases),
            took_s=round(time.perf_counter() - started, 2),
            note=_note(len(data.events)),
        )

    async def _flags(self, data: Collected, setup: Setup) -> list[Flag]:
        key = setup.key()
        if key not in self._cache:
            self._cache[key] = await asyncio.to_thread(replay, data, setup)
        return self._cache[key]


def replay(data: Collected, setup: Setup) -> list[Flag]:
    """Every flag the detector would have left standing over the collected events."""
    holder: dict[str, datetime] = {}

    def clock() -> datetime:
        return holder["now"]

    detector = Detector(
        IdGenerator(clock, random.Random(0)),
        config=setup.config,
        clock=clock,
        profiles=data.accounts,
        data_rules=setup.data_rules,
        switched_off=setup.off,
    )
    standing: dict[str, Flag] = {}
    for event in data.events:
        holder["now"] = event.occurred_at
        for flag in detector.process(event):
            if flag.status == "superseded":
                standing.pop(flag.flag_id, None)
            else:
                standing[flag.flag_id] = flag
        detector.take_dry_runs()
    return list(standing.values())


def _overlaps_any(flag: Flag, others: Iterable[Flag]) -> bool:
    accounts = set(flag.account_ids)
    return any(accounts & set(other.account_ids) for other in others)


def _known(flag: Flag, cases: list[CaseOutcome]) -> str:
    accounts = set(flag.account_ids)
    related = [c for c in cases if accounts & set(c.account_ids)]
    person = [c.person_fraud for c in related if c.person_fraud is not None]
    if person:
        return "person_fraud" if any(person) else "person_not_fraud"
    ai = [c.ai_fraud for c in related if c.ai_fraud is not None]
    if ai:
        return "ai_fraud" if any(ai) else "ai_not_fraud"
    return "not_investigated"


def _outcomes(flags: list[Flag], cases: list[CaseOutcome], others: list[Flag]) -> Outcomes:
    found = Outcomes(
        groups=len(flags),
        accounts=len({a for f in flags for a in f.account_ids}),
        high=sum(f.severity.value == "high" for f in flags),
        medium=sum(f.severity.value == "medium" for f in flags),
        low=sum(f.severity.value == "low" for f in flags),
        also_flagged_by_others=sum(_overlaps_any(f, others) for f in flags),
    )
    counts = found.model_dump()
    for flag in flags:
        counts[_known(flag, cases)] += 1
    return Outcomes.model_validate(counts)


def _examples(flags: list[Flag], cases: list[CaseOutcome]) -> list[Example]:
    rank = {"high": 0, "medium": 1, "low": 2}
    chosen = sorted(flags, key=lambda f: (rank[f.severity.value], f.created_at))[:EXAMPLES]
    return [
        Example(
            severity=f.severity.value,
            account_ids=list(f.account_ids),
            at=f.created_at,
            reason=f.reason,
            events=len(f.triggering_event_ids),
            known=_known(f, cases),
        )
        for f in chosen
    ]


def _note(events: int) -> str:
    if not events:
        return "No collected data yet: nothing to replay."
    return (
        "Counted by code over the collected events. Fraud or not is known only where a case on "
        "the same accounts was decided, by a person or by the investigator alone; the rest was "
        "never investigated."
    )
