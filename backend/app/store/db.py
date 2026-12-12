from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Float,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    event,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.types import TypeDecorator


class UTCDateTime(TypeDecorator[datetime]):
    """SQLite has no timezone-aware type: store UTC, and hand back UTC-aware datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetimes are not allowed")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


metadata = MetaData()

events_table = Table(
    "events",
    metadata,
    Column("event_id", String, primary_key=True),
    Column("type", String, nullable=False),
    Column("account_id", String, nullable=False),
    Column("occurred_at", UTCDateTime, nullable=False),
    Column("payload", JSON, nullable=False),
    Index("ix_events_account_time", "account_id", "occurred_at"),
    Index("ix_events_type_time", "type", "occurred_at"),
    Index("ix_events_time", "occurred_at"),
)

accounts_table = Table(
    "accounts",
    metadata,
    Column("account_id", String, primary_key=True),
    Column("display_name", String, nullable=False),
    Column("country", String, nullable=False),
    Column("signed_up_at", UTCDateTime, nullable=False),
    Column("home_ip", String, nullable=False),
    Column("devices", JSON, nullable=False),
    Column("instruments", JSON, nullable=False),
    Column("profile", String, nullable=False),
)

# Every tick, numbered in the order it arrived. Two ticks can share a symbol and a second
# (a live and a simulated one at a switch between feeds), and both are kept.
ticks_table = Table(
    "ticks",
    metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("symbol", String, nullable=False),
    Column("epoch", Integer, nullable=False),
    Column("quote", Float, nullable=False),
    Column("bid", Float, nullable=False),
    Column("ask", Float, nullable=False),
    Column("pip_size", Integer, nullable=False),
    Column("source", String, nullable=False),
    Index("ix_ticks_symbol_epoch", "symbol", "epoch"),
    Index("ix_ticks_epoch", "epoch"),
)

flags_table = Table(
    "flags",
    metadata,
    Column("flag_id", String, primary_key=True),
    Column("rule_id", String, nullable=False),
    Column("account_ids", JSON, nullable=False),
    Column("triggering_event_ids", JSON, nullable=False),
    Column("severity", String, nullable=False),
    Column("reason", String, nullable=False),
    Column("created_at", UTCDateTime, nullable=False),
    Column("status", String, nullable=False),
    Column("supersedes", JSON, nullable=False),
    Index("ix_flags_status_time", "status", "created_at"),
)


# One row per case file. The whole case (flag, report, trace) is kept as one JSON document;
# the columns beside it are only there to look cases up.
cases_table = Table(
    "cases",
    metadata,
    Column("case_id", String, primary_key=True),
    Column("flag_id", String, nullable=False, unique=True),
    Column("status", String, nullable=False),
    Column("created_at", UTCDateTime, nullable=False),
    Column("updated_at", UTCDateTime, nullable=False),
    Column("document", JSON, nullable=False),
    Index("ix_cases_status_time", "status", "created_at"),
)

# Simulated actions applied when a person approves a case file. Events are never edited: a
# held withdrawal is a row here that names the withdrawal event.
actions_table = Table(
    "actions",
    metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("case_id", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("account_id", String, nullable=False),
    Column("event_id", String, nullable=True),
    Column("applied_at", UTCDateTime, nullable=False),
    Index("ix_actions_account", "account_id"),
    Index("ix_actions_event", "event_id"),
)


class Database:
    """One SQLite file. The whole world lives in it and is rebuilt on every start."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.engine: AsyncEngine = create_async_engine(f"sqlite+aiosqlite:///{path}")

        @event.listens_for(self.engine.sync_engine, "connect")
        def _configure(connection: Any, _record: Any) -> None:
            cursor = connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")  # readers do not block the writer
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()

    async def create_schema(self, *, fresh: bool = False) -> None:
        async with self.engine.begin() as connection:
            if fresh:
                await connection.run_sync(metadata.drop_all)
            await connection.run_sync(metadata.create_all)

    async def dispose(self) -> None:
        await self.engine.dispose()
