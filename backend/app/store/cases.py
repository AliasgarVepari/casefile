from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert

from app.domain.cases import CaseFile, CaseStatus
from app.store.db import Database, cases_table

_c = cases_table.c


def _to_case(row: Any) -> CaseFile:
    return CaseFile.model_validate(row.document)


class CaseStore:
    """The latest state of every case file, one per flag. Saved again on every change."""

    def __init__(self, db: Database) -> None:
        self._engine = db.engine

    async def save(self, case: CaseFile) -> None:
        values = {
            "case_id": case.case_id,
            "flag_id": case.flag_id,
            "status": case.status,
            "created_at": case.created_at,
            "updated_at": case.updated_at,
            "document": case.model_dump(mode="json"),
        }
        statement = insert(cases_table).values(values)
        statement = statement.on_conflict_do_update(
            index_elements=["case_id"],
            set_={name: statement.excluded[name] for name in values if name != "case_id"},
        )
        async with self._engine.begin() as connection:
            await connection.execute(statement)

    async def _one(self, condition: Any) -> CaseFile | None:
        async with self._engine.connect() as connection:
            row = (await connection.execute(select(cases_table).where(condition))).first()
        return _to_case(row) if row else None

    async def get(self, case_id: str) -> CaseFile | None:
        return await self._one(_c.case_id == case_id)

    async def for_flag(self, flag_id: str) -> CaseFile | None:
        return await self._one(_c.flag_id == flag_id)

    async def list(self, *, status: CaseStatus | None = None, limit: int = 100) -> list[CaseFile]:
        """Newest first."""
        statement = select(cases_table)
        if status is not None:
            statement = statement.where(_c.status == status)
        statement = statement.order_by(_c.created_at.desc(), _c.case_id.desc()).limit(limit)
        async with self._engine.connect() as connection:
            return [_to_case(row) for row in await connection.execute(statement)]

    async def count(self, *, status: CaseStatus | None = None) -> int:
        statement = select(func.count()).select_from(cases_table)
        if status is not None:
            statement = statement.where(_c.status == status)
        async with self._engine.connect() as connection:
            return (await connection.execute(statement)).scalar_one()
