from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert

from app.domain.accounts import Account
from app.store.db import Database, accounts_table


class AccountStore:
    def __init__(self, db: Database) -> None:
        self._engine = db.engine

    async def upsert_many(self, accounts: Sequence[Account]) -> None:
        if not accounts:
            return
        statement = insert(accounts_table)
        statement = statement.on_conflict_do_update(
            index_elements=["account_id"],
            set_={
                column.name: statement.excluded[column.name]
                for column in accounts_table.c
                if not column.primary_key
            },
        )
        rows = [account.model_dump(mode="json") for account in accounts]
        for row, account in zip(rows, accounts, strict=True):
            row["signed_up_at"] = account.signed_up_at  # the column type wants a datetime
        async with self._engine.begin() as connection:
            await connection.execute(statement, rows)

    async def get(self, account_id: str) -> Account | None:
        statement = select(accounts_table).where(accounts_table.c.account_id == account_id)
        async with self._engine.connect() as connection:
            row = (await connection.execute(statement)).mappings().first()
        return None if row is None else Account.model_validate(dict(row))

    async def count(self) -> int:
        statement = select(func.count()).select_from(accounts_table)
        async with self._engine.connect() as connection:
            return (await connection.execute(statement)).scalar_one()
