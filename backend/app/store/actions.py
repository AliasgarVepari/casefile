from datetime import datetime
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import and_, select
from sqlalchemy.dialects.sqlite import insert

from app.domain.cases import AppliedAction, RecommendedAction
from app.store.db import Database, actions_table

_c = actions_table.c


class StoredAction(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    kind: RecommendedAction
    account_id: str
    event_id: str | None
    applied_at: AwareDatetime


class ActionStore:
    """Simulated actions applied by approved case files: held withdrawals, restricted
    accounts, and so on. Nothing here touches a real account."""

    def __init__(self, db: Database) -> None:
        self._engine = db.engine

    async def apply(self, case_id: str, actions: list[AppliedAction], at: datetime) -> None:
        if not actions:
            return
        rows = [{**a.model_dump(), "case_id": case_id, "applied_at": at} for a in actions]
        async with self._engine.begin() as connection:
            await connection.execute(insert(actions_table), rows)

    async def for_account(self, account_id: str) -> list[StoredAction]:
        return await self._select(_c.account_id == account_id)

    async def withdrawal_held(self, event_id: str) -> bool:
        return bool(await self._select(and_(_c.event_id == event_id, _c.kind == "hold_withdrawal")))

    async def _select(self, condition: Any) -> list[StoredAction]:
        statement = select(actions_table).where(condition).order_by(_c.seq)
        async with self._engine.connect() as connection:
            rows = await connection.execute(statement)
            return [StoredAction.model_validate(dict(row._mapping)) for row in rows]
