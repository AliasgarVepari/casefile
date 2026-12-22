"""Collected data (docs/design.md, section 7): what rule proposals read and backtests replay.

Every event, every account profile and the outcome of every case, kept in the learning database
so they outlive worlds. Events are capped (`collected_max_events`, a console setting): the
oldest go first. Totals of events, investigated cases and reviewed cases only ever go up; the
proposal triggers count from them.

Case outcomes are what a person or the investigator concluded, never the simulator's answers.
"""

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Integer,
    MetaData,
    String,
    Table,
    func,
    select,
)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.bus.base import EventBus
from app.bus.topics import ACCOUNTS, CASES, EVENTS
from app.domain.accounts import Account
from app.domain.cases import CaseFile
from app.domain.events import Event, EventType
from app.store.db import UTCDateTime

logger = logging.getLogger(__name__)

_metadata = MetaData()
_events = Table(
    "collected_events",
    _metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("event_id", String, nullable=False, unique=True),
    Column("occurred_at", String, nullable=False, index=True),
    Column("type", String, nullable=False),
    Column("account_id", String, nullable=False, index=True),
    Column("payload", JSON, nullable=False),
)
_accounts = Table(
    "collected_accounts",
    _metadata,
    Column("account_id", String, primary_key=True),
    Column("document", JSON, nullable=False),
)
_cases = Table(
    "collected_cases",
    _metadata,
    Column("case_id", String, primary_key=True),
    Column("rule_id", String, nullable=False, index=True),
    Column("severity", String, nullable=False),
    Column("account_ids", JSON, nullable=False),
    Column("flagged_at", UTCDateTime, nullable=False),
    Column("investigated", Boolean, nullable=False),
    # The investigator's view: True when its typology names a fraud. None: no case file.
    Column("ai_fraud", Boolean, nullable=True),
    Column("decision", String, nullable=True),
    Column("reviewed_at", UTCDateTime, nullable=True),
)
_totals = Table(
    "collected_totals",
    _metadata,
    Column("name", String, primary_key=True),
    Column("value", Integer, nullable=False),
)

TOTALS = ("events", "investigated", "reviewed")


@dataclass(frozen=True)
class CaseOutcome:
    case_id: str
    rule_id: str
    severity: str
    account_ids: tuple[str, ...]
    flagged_at: datetime
    ai_fraud: bool | None
    decision: str | None

    @property
    def person_fraud(self) -> bool | None:
        """What the reviewer's decision says about fraud: approving agrees with the
        investigator, rejecting disagrees. None: nobody reviewed it, or there was no case file."""
        if self.decision is None or self.ai_fraud is None:
            return None
        return self.ai_fraud if self.decision == "approve" else not self.ai_fraud


@dataclass(frozen=True)
class Collected:
    """A snapshot to backtest on, oldest event first."""

    events: list[Event]
    accounts: list[Account]
    cases: list[CaseOutcome]
    # The newest event's sequence number: two snapshots with the same one hold the same events.
    last_seq: int


class CollectedData:
    def __init__(self, engine: AsyncEngine, *, max_events: int = 200_000) -> None:
        self._engine = engine
        self.max_events = max_events
        self.changes = 0
        """Goes up on every write in this process, so a reader can tell its copy is stale."""
        self._inserted_since_prune = 0

    async def create_schema(self) -> None:
        async with self._engine.begin() as connection:
            await connection.run_sync(_metadata.create_all)

    # --- writing ---

    async def add_events(self, events: Iterable[Event]) -> int:
        rows = [
            {
                "event_id": e.event_id,
                "occurred_at": e.occurred_at.isoformat(),
                "type": e.type.value,
                "account_id": e.account_id,
                "payload": e.payload,
            }
            for e in events
        ]
        if not rows:
            return 0
        async with self._engine.begin() as connection:
            result = await connection.execute(
                insert(_events).on_conflict_do_nothing(index_elements=["event_id"]), rows
            )
            added = max(result.rowcount or 0, 0)
            await _bump(connection, "events", added)
        self.changes += 1
        self._inserted_since_prune += added
        if self._inserted_since_prune >= 1_000:
            await self.prune()
        return added

    async def prune(self) -> int:
        """Drop the oldest events beyond the cap. Returns how many went."""
        self._inserted_since_prune = 0
        async with self._engine.begin() as connection:
            held = (
                await connection.execute(select(func.count()).select_from(_events))
            ).scalar_one()
            extra = held - self.max_events
            if extra <= 0:
                return 0
            cutoff = (
                await connection.execute(
                    select(_events.c.seq).order_by(_events.c.seq).offset(extra - 1).limit(1)
                )
            ).scalar_one()
            await connection.execute(_events.delete().where(_events.c.seq <= cutoff))
        self.changes += 1
        return extra

    async def add_accounts(self, accounts: Iterable[Account]) -> None:
        rows = [
            {"account_id": a.account_id, "document": a.model_dump(mode="json")} for a in accounts
        ]
        if not rows:
            return
        statement = insert(_accounts)
        statement = statement.on_conflict_do_update(
            index_elements=["account_id"], set_={"document": statement.excluded.document}
        )
        async with self._engine.begin() as connection:
            await connection.execute(statement, rows)
        self.changes += 1

    async def add_case(self, case: CaseFile) -> None:
        """Keep a case's latest outcome. Counts it as investigated, then reviewed, once each."""
        report = case.report
        row = {
            "case_id": case.case_id,
            "rule_id": case.flag.rule_id,
            "severity": case.flag.severity.value,
            "account_ids": sorted(
                {*case.flag.account_ids, *(report.account_ids if report else ())}
            ),
            "flagged_at": case.flag.created_at,
            "investigated": report is not None,
            "ai_fraud": None if report is None else report.typology != "no_fraud_found",
            "decision": None if case.review is None else case.review.decision,
            "reviewed_at": None if case.review is None else case.review.reviewed_at,
        }
        async with self._engine.begin() as connection:
            before = (
                await connection.execute(select(_cases).where(_cases.c.case_id == case.case_id))
            ).first()
            statement = insert(_cases)
            statement = statement.on_conflict_do_update(
                index_elements=["case_id"],
                set_={k: statement.excluded[k] for k in row if k != "case_id"},
            )
            await connection.execute(statement, [row])
            if row["investigated"] and (before is None or not before.investigated):
                await _bump(connection, "investigated", 1)
            if row["decision"] is not None and (before is None or before.decision is None):
                await _bump(connection, "reviewed", 1)
        self.changes += 1

    # --- reading ---

    async def totals(self) -> dict[str, int]:
        async with self._engine.connect() as connection:
            rows = (await connection.execute(select(_totals))).all()
        found = {row.name: int(row.value) for row in rows}
        return {name: found.get(name, 0) for name in TOTALS}

    async def counts(self) -> dict[str, Any]:
        async with self._engine.connect() as connection:
            events = (
                await connection.execute(select(func.count()).select_from(_events))
            ).scalar_one()
            span = (
                await connection.execute(
                    select(func.min(_events.c.occurred_at), func.max(_events.c.occurred_at))
                )
            ).one()
            accounts = await _count(connection, _accounts)
            cases = (
                await connection.execute(select(func.count()).select_from(_cases))
            ).scalar_one()
        return {
            "events": int(events),
            "first_event_at": span[0],
            "last_event_at": span[1],
            "accounts": int(accounts),
            "cases": int(cases),
            "max_events": self.max_events,
        }

    async def snapshot(self) -> Collected:
        async with self._engine.connect() as connection:
            event_rows = (
                await connection.execute(
                    select(_events).order_by(_events.c.occurred_at, _events.c.seq)
                )
            ).all()
            account_rows = (await connection.execute(select(_accounts))).all()
            case_rows = (await connection.execute(select(_cases))).all()
        return await asyncio.to_thread(_build, event_rows, account_rows, case_rows)


def _build(event_rows: list[Any], account_rows: list[Any], case_rows: list[Any]) -> Collected:
    # Written by this app after validation, so they are rebuilt without checking again.
    events = [
        Event.model_construct(
            event_id=row.event_id,
            type=EventType(row.type),
            account_id=row.account_id,
            occurred_at=datetime.fromisoformat(row.occurred_at),
            payload=row.payload,
        )
        for row in event_rows
    ]
    accounts = [Account.model_validate(row.document) for row in account_rows]
    cases = [
        CaseOutcome(
            case_id=row.case_id,
            rule_id=row.rule_id,
            severity=row.severity,
            account_ids=tuple(row.account_ids),
            flagged_at=row.flagged_at,
            ai_fraud=row.ai_fraud,
            decision=row.decision,
        )
        for row in case_rows
    ]
    last_seq = max((row.seq for row in event_rows), default=0)
    return Collected(events, accounts, cases, last_seq)


async def _count(connection: Any, table: Table) -> int:
    return int((await connection.execute(select(func.count()).select_from(table))).scalar_one())


async def _bump(connection: Any, name: str, by: int) -> None:
    if by <= 0:
        return
    statement = insert(_totals).values(name=name, value=by)
    statement = statement.on_conflict_do_update(
        index_elements=["name"], set_={"value": _totals.c.value + by}
    )
    await connection.execute(statement)


class CollectedWriter:
    """Follows the world's events, accounts and cases into the collected data. Lossless: what
    it misses, no backtest would ever see. Events are written in batches."""

    def __init__(self, bus: EventBus, collected: CollectedData, *, batch: int = 500) -> None:
        self._events = bus.subscribe(EVENTS, name="collected-events")
        self._accounts = bus.subscribe(ACCOUNTS, name="collected-accounts")
        self._cases = bus.subscribe(CASES, name="collected-cases")
        self._collected = collected
        self._batch = batch
        self._pending: list[Event] = []
        self.events_written = 0

    async def run_events(self) -> None:
        async for event in self._events:
            self._pending.append(event)
            if len(self._pending) >= self._batch:
                await self.flush()

    async def run_flusher(self, every_s: float = 1.0) -> None:
        """Writes what is waiting at least this often, so a quiet world is not held back."""
        while True:
            await asyncio.sleep(every_s)
            await self.flush()

    async def flush(self) -> None:
        if not self._pending:
            return
        taken, self._pending = self._pending, []
        try:
            self.events_written += await self._collected.add_events(taken)
        except Exception:
            logger.exception("could not collect %d events", len(taken))

    async def run_accounts(self) -> None:
        async for account in self._accounts:
            try:
                await self._collected.add_accounts([account])
            except Exception:
                logger.exception("could not collect account %s", account.account_id)

    async def run_cases(self) -> None:
        async for case in self._cases:
            try:
                await self._collected.add_case(case)
            except Exception:
                logger.exception("could not collect case %s", case.case_id)
