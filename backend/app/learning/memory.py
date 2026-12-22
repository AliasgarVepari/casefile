"""Past cases, kept with their verdicts, and the search over them (docs/design.md, section 3).

A record stands alone: it names no event, because events belong to one world and a world reset
wipes them. A past case is context for the investigator, never evidence.
"""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import JSON, Column, MetaData, String, Table, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.domain.cases import Decision
from app.domain.flags import Flag, Severity
from app.learning.db import learning_engine
from app.learning.features import Features, flag_features
from app.learning.similarity import MemoryConfig, score
from app.store import AccountStore, EventStore

Reviewer = Literal["person", "simulated"]
# On equal scores: a person's verdict first, then the simulated reviewer's, then none.
_REVIEWER_RANK = {"person": 0, "simulated": 1, None: 2}


class MemoryRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    rule_id: str
    severity: Severity
    # Written by the rule's code, never by a model or a customer.
    flag_reason: str
    features: Features
    typology: str
    recommended_action: str
    confidence: float
    model: str | None = None
    # The playbook versions the investigator had (none before playbooks, or in fast-forward).
    playbooks: dict[str, int] = {}
    investigated_at: AwareDatetime
    decision: Decision | None = None
    # Written by the reviewer: untrusted text, shown to the model only inside a tool result.
    reason: str | None = None
    reviewer: Reviewer | None = None
    reviewed_at: AwareDatetime | None = None


@dataclass(frozen=True)
class Match:
    record: MemoryRecord
    score: float


@dataclass(frozen=True)
class SimilarCases:
    matches: list[Match]
    # Decisions among the `count_k` closest cases.
    counted: int
    approved: int
    rejected: int
    undecided: int


_metadata = MetaData()
_memory = Table(
    "memory",
    _metadata,
    Column("case_id", String, primary_key=True),
    Column("rule_id", String, nullable=False, index=True),
    Column("document", JSON, nullable=False),
)


class MemoryStore:
    """Its own SQLite file, which outlives every world."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._engine: AsyncEngine = learning_engine(path)

    async def create_schema(self) -> None:
        async with self._engine.begin() as connection:
            await connection.run_sync(_metadata.create_all)

    async def dispose(self) -> None:
        await self._engine.dispose()

    async def save(self, record: MemoryRecord) -> None:
        await self.save_many([record])

    async def save_many(self, records: list[MemoryRecord]) -> None:
        """Insert or replace, in one transaction."""
        if not records:
            return
        values = [
            {"case_id": r.case_id, "rule_id": r.rule_id, "document": r.model_dump(mode="json")}
            for r in records
        ]
        statement = insert(_memory)
        statement = statement.on_conflict_do_update(
            index_elements=["case_id"],
            set_={"rule_id": statement.excluded.rule_id, "document": statement.excluded.document},
        )
        async with self._engine.begin() as connection:
            await connection.execute(statement, values)

    async def count(self) -> int:
        async with self._engine.connect() as connection:
            return (
                await connection.execute(select(func.count()).select_from(_memory))
            ).scalar_one()

    async def get(self, case_id: str) -> MemoryRecord | None:
        async with self._engine.connect() as connection:
            row = (
                await connection.execute(select(_memory).where(_memory.c.case_id == case_id))
            ).first()
        return None if row is None else MemoryRecord.model_validate(row.document)

    async def review(
        self,
        case_id: str,
        decision: Decision,
        reason: str | None,
        *,
        reviewer: Reviewer,
        at: datetime,
    ) -> None:
        """Record a verdict on a remembered case. A case not remembered is ignored."""
        found = await self.get(case_id)
        if found is None:
            return
        await self.save(
            found.model_copy(
                update={
                    "decision": decision,
                    "reason": reason,
                    "reviewer": reviewer,
                    "reviewed_at": at,
                }
            )
        )

    async def all(self, rule_id: str | None = None) -> list[MemoryRecord]:
        statement = select(_memory).order_by(_memory.c.case_id)
        if rule_id is not None:
            statement = statement.where(_memory.c.rule_id == rule_id)
        async with self._engine.connect() as connection:
            rows = await connection.execute(statement)
            return [MemoryRecord.model_validate(row.document) for row in rows]

    async def similar(self, rule_id: str, features: Features, config: MemoryConfig) -> SimilarCases:
        """Past cases of the same rule, most alike first."""
        return rank(await self.all(rule_id), rule_id, features, config)


class FrozenMemory:
    """A memory that never changes, for replays: the committed seed, read once.

    A recorded investigation consulted this memory when it was recorded. The scenario replays
    exactly, so its features, and so the past cases found, are the same as when it was
    recorded, and the replay can check the tool's result like any other. A memory that grows
    with the site's own cases would find different ones, and no recording could replay."""

    def __init__(self, records: Iterable[MemoryRecord]) -> None:
        self._records = sorted(records, key=lambda r: r.case_id)

    def __len__(self) -> int:
        return len(self._records)

    async def all(self, rule_id: str | None = None) -> list[MemoryRecord]:
        return [r for r in self._records if rule_id is None or r.rule_id == rule_id]

    async def similar(self, rule_id: str, features: Features, config: MemoryConfig) -> SimilarCases:
        return rank(await self.all(rule_id), rule_id, features, config)


class Remembers(Protocol):
    async def similar(
        self, rule_id: str, features: Features, config: MemoryConfig
    ) -> SimilarCases: ...


def rank(
    records: list[MemoryRecord], rule_id: str, features: Features, config: MemoryConfig
) -> SimilarCases:
    """Past cases of the same rule, most alike first."""
    scored = [
        Match(record, score(rule_id, features, record.features, config)) for record in records
    ]
    scored.sort(
        key=lambda m: (
            -round(m.score, 6),
            _REVIEWER_RANK[m.record.reviewer],
            -m.record.investigated_at.timestamp(),
            m.record.case_id,
        )
    )
    closest = scored[: config.count_k]
    return SimilarCases(
        matches=scored[: config.top_k],
        counted=len(closest),
        approved=sum(m.record.decision == "approve" for m in closest),
        rejected=sum(m.record.decision == "reject" for m in closest),
        undecided=sum(m.record.decision is None for m in closest),
    )


FindFlag = Callable[[str], Awaitable[Flag | None]]


class MemoryLookup:
    """What the memory tool needs: the memory, this world's stores, and a way to find a flag."""

    def __init__(
        self,
        memory: Remembers,
        events: EventStore,
        accounts: AccountStore,
        find_flag: FindFlag,
        config: MemoryConfig | None = None,
    ) -> None:
        self.memory = memory
        self._events = events
        self._accounts = accounts
        self._find_flag = find_flag
        self.config = config or MemoryConfig()

    async def similar_to(self, flag_id: str, *, current: Flag | None = None) -> SimilarCases | None:
        """Past cases like this flag's, or None if there is no such flag. `current`, the flag
        under investigation, is used without a lookup."""
        if current is not None and current.flag_id == flag_id:
            flag: Flag | None = current
        else:
            flag = await self._find_flag(flag_id)
        if flag is None:
            return None
        features = await flag_features(flag, self._events, self._accounts)
        return await self.memory.similar(flag.rule_id, features, self.config)
