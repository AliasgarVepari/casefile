"""The change log: every change a person makes in the console, with what it was before."""

from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel
from sqlalchemy import JSON, Column, Integer, MetaData, String, Table, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.store.db import UTCDateTime

Area = Literal["setting", "playbook", "draft", "rule"]

_metadata = MetaData()
_changes = Table(
    "changes",
    _metadata,
    Column("change_id", Integer, primary_key=True, autoincrement=True),
    Column("at", UTCDateTime, nullable=False),
    Column("area", String, nullable=False),
    Column("target", String, nullable=False),
    Column("summary", String, nullable=False),
    Column("before", JSON, nullable=True),
    Column("after", JSON, nullable=True),
)


class Change(BaseModel):
    change_id: int
    at: AwareDatetime
    area: Area
    # What changed: a setting's name, a playbook, a draft's ID.
    target: str
    summary: str
    before: Any = None
    after: Any = None


class ChangeLog:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def create_schema(self) -> None:
        async with self._engine.begin() as connection:
            await connection.run_sync(_metadata.create_all)

    async def record(
        self,
        at: datetime,
        area: Area,
        target: str,
        summary: str,
        *,
        before: Any = None,
        after: Any = None,
    ) -> None:
        values = {
            "at": at,
            "area": area,
            "target": target,
            "summary": summary,
            "before": before,
            "after": after,
        }
        async with self._engine.begin() as connection:
            await connection.execute(_changes.insert().values(values))

    async def recent(self, limit: int = 100, area: Area | None = None) -> list[Change]:
        query = select(_changes).order_by(_changes.c.change_id.desc()).limit(limit)
        if area is not None:
            query = query.where(_changes.c.area == area)
        async with self._engine.connect() as connection:
            rows = (await connection.execute(query)).all()
        return [Change.model_validate(dict(row._mapping)) for row in rows]
