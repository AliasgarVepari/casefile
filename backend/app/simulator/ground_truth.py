"""The answers: which scenarios were played, on which accounts, with which events.

Only the scorecard may read this. Detection and the agent must work from the events alone;
`tests/test_isolation.py` fails if they import this module or mention its table. To keep it
out of reach, the table is not part of the shared schema in `app.store.db`, and records are
written straight to the database, never published on the bus.
"""

from typing import Any, Literal, get_args

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import JSON, Boolean, Column, Integer, MetaData, String, Table, select
from sqlalchemy.dialects.sqlite import insert

from app.domain.cases import Typology
from app.store.db import Database, UTCDateTime

ScenarioCode = Literal[
    # Level 1: one rule, graded as the truth would have it.
    "F1", "F2", "F3", "F4", "F5", "D1", "D2", "D3", "D4",
    # Level 2: graded wrongly by the rules.
    "H1", "H2", "H3", "H4", "H5", "H6", "H7", "H8",
    # Level 3: fraud no rule flags.
    "X1", "X2", "X3", "X4", "X5",
]  # fmt: skip
# The answers can name patterns a case file cannot yet: level 3's, which no rule flags. They
# join the case file's typologies once a rule catches them (docs/design.md, section 5).
ScenarioTypology = Literal[
    Typology,
    "hedging_ring",
    "structuring",
    "multi_accounting",
]
assert set(get_args(Typology)) < set(get_args(ScenarioTypology))
# Look-alikes are recorded as "no_fraud_found", the answer a correct case file gives.
Origin = Literal["injected", "random"]


class ScenarioRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    scenario: ScenarioCode
    level: int = 1
    fraud: bool
    typology: ScenarioTypology
    origin: Origin
    account_ids: list[str]
    # Every event the scenario produced, in order. Background events on the same accounts
    # during the scenario are not included.
    event_ids: list[str]
    started_at: AwareDatetime
    finished_at: AwareDatetime | None


_metadata = MetaData()

_table = Table(
    "ground_truth",
    _metadata,
    Column("run_id", String, primary_key=True),
    Column("scenario", String, nullable=False),
    Column("level", Integer, nullable=False, default=1),
    Column("fraud", Boolean, nullable=False),
    Column("typology", String, nullable=False),
    Column("origin", String, nullable=False),
    Column("account_ids", JSON, nullable=False),
    Column("event_ids", JSON, nullable=False),
    Column("started_at", UTCDateTime, nullable=False),
    Column("finished_at", UTCDateTime, nullable=True),
)
_c = _table.c


def _to_record(row: Any) -> ScenarioRecord:
    return ScenarioRecord.model_validate(dict(row._mapping))


class GroundTruthStore:
    def __init__(self, db: Database) -> None:
        self._engine = db.engine

    async def create_schema(self, *, fresh: bool = False) -> None:
        async with self._engine.begin() as connection:
            if fresh:
                await connection.run_sync(_metadata.drop_all)
            await connection.run_sync(_metadata.create_all)

    async def save(self, record: ScenarioRecord) -> None:
        """Insert or replace: a scenario is saved when it starts and again when it ends."""
        values = record.model_dump()
        statement = insert(_table).values(values)
        statement = statement.on_conflict_do_update(
            index_elements=["run_id"],
            set_={name: statement.excluded[name] for name in values if name != "run_id"},
        )
        async with self._engine.begin() as connection:
            await connection.execute(statement)

    async def get(self, run_id: str) -> ScenarioRecord | None:
        async with self._engine.connect() as connection:
            row = (await connection.execute(select(_table).where(_c.run_id == run_id))).first()
        return _to_record(row) if row else None

    async def all(self) -> list[ScenarioRecord]:
        statement = select(_table).order_by(_c.started_at, _c.run_id)
        async with self._engine.connect() as connection:
            return [_to_record(row) for row in await connection.execute(statement)]

    async def count(self) -> int:
        return len(await self.all())
