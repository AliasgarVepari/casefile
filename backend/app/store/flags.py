from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert

from app.domain.flags import Flag, FlagStatus
from app.store.db import Database, flags_table

_c = flags_table.c


def _to_flag(row: Any) -> Flag:
    return Flag.model_validate(dict(row._mapping))


class FlagStore:
    """The latest state of every flag. A flag is saved again whenever its status changes."""

    def __init__(self, db: Database) -> None:
        self._engine = db.engine

    async def save(self, flag: Flag) -> None:
        values = flag.model_dump()
        statement = insert(flags_table).values(values)
        statement = statement.on_conflict_do_update(
            index_elements=["flag_id"],
            set_={name: statement.excluded[name] for name in values if name != "flag_id"},
        )
        async with self._engine.begin() as connection:
            await connection.execute(statement)

    async def get(self, flag_id: str) -> Flag | None:
        async with self._engine.connect() as connection:
            statement = select(flags_table).where(_c.flag_id == flag_id)
            row = (await connection.execute(statement)).first()
        return _to_flag(row) if row else None

    async def list(self, *, status: FlagStatus | None = None, limit: int = 100) -> list[Flag]:
        """Newest first."""
        statement = select(flags_table)
        if status is not None:
            statement = statement.where(_c.status == status)
        statement = statement.order_by(_c.created_at.desc(), _c.flag_id.desc()).limit(limit)
        async with self._engine.connect() as connection:
            return [_to_flag(row) for row in await connection.execute(statement)]

    async def count(self, *, status: FlagStatus | None = None) -> int:
        statement = select(func.count()).select_from(flags_table)
        if status is not None:
            statement = statement.where(_c.status == status)
        async with self._engine.connect() as connection:
            return (await connection.execute(statement)).scalar_one()
