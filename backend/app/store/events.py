from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.sqlite import insert

from app.domain.events import Event, EventType
from app.store.db import Database, events_table

_t = events_table.c

# Payload fields that identify a device, a network or a payment instrument.
PayloadField = Literal["device_fp", "ip", "instrument_fp", "destination_fp"]


def _to_event(row: Any) -> Event:
    return Event(
        event_id=row.event_id,
        type=row.type,
        account_id=row.account_id,
        occurred_at=row.occurred_at,
        payload=row.payload,
    )


class EventStore:
    """Append-only log of every event. Events are never updated or deleted."""

    def __init__(self, db: Database) -> None:
        self._engine = db.engine

    async def append(self, events: Sequence[Event]) -> None:
        """Store events. One that is already stored is skipped, so redelivery is harmless."""
        if not events:
            return
        rows = [
            {
                "event_id": e.event_id,
                "type": e.type.value,
                "account_id": e.account_id,
                "occurred_at": e.occurred_at,
                "payload": e.payload,
            }
            for e in events
        ]
        statement = insert(events_table).on_conflict_do_nothing(index_elements=["event_id"])
        async with self._engine.begin() as connection:
            await connection.execute(statement, rows)

    async def get_many(self, event_ids: Iterable[str]) -> list[Event]:
        """The events with these IDs, oldest first. Unknown IDs are left out."""
        statement = (
            select(events_table)
            .where(_t.event_id.in_(list(event_ids)))
            .order_by(_t.occurred_at, _t.event_id)
        )
        async with self._engine.connect() as connection:
            return [_to_event(row) for row in await connection.execute(statement)]

    async def query(
        self,
        *,
        account_id: str | None = None,
        types: Sequence[EventType] | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 100,
    ) -> list[Event]:
        """The most recent `limit` matching events, oldest first.

        The time window includes `since` and excludes `until`.
        """
        statement = select(events_table)
        if account_id is not None:
            statement = statement.where(_t.account_id == account_id)
        if types is not None:
            statement = statement.where(_t.type.in_([t.value for t in types]))
        if since is not None:
            statement = statement.where(_t.occurred_at >= since)
        if until is not None:
            statement = statement.where(_t.occurred_at < until)
        statement = statement.order_by(_t.occurred_at.desc(), _t.event_id.desc()).limit(limit)
        async with self._engine.connect() as connection:
            rows = (await connection.execute(statement)).all()
        return [_to_event(row) for row in reversed(rows)]

    async def with_values(
        self,
        fields: Sequence[PayloadField],
        values: Iterable[str],
        *,
        exclude_account: str | None = None,
        limit: int = 500,
    ) -> list[Event]:
        """Events whose payload holds one of `values` in any of `fields`, oldest first.

        Used to find accounts that share a device, an IP address or a payment instrument.
        """
        wanted = sorted(set(values))
        if not wanted or not fields:
            return []
        statement = select(events_table).where(
            or_(*(_t.payload[name].as_string().in_(wanted) for name in fields))
        )
        if exclude_account is not None:
            statement = statement.where(_t.account_id != exclude_account)
        statement = statement.order_by(_t.occurred_at, _t.event_id).limit(limit)
        async with self._engine.connect() as connection:
            return [_to_event(row) for row in await connection.execute(statement)]

    async def count(self) -> int:
        async with self._engine.connect() as connection:
            return (
                await connection.execute(select(func.count()).select_from(events_table))
            ).scalar_one()
