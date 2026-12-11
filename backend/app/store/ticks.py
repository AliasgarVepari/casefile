from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, func, insert, select

from app.domain.market import MarketWindow, Tick
from app.store.db import Database, ticks_table

_t = ticks_table.c
_FIELDS = tuple(_t[name] for name in Tick.model_fields)


def _epoch(moment: datetime) -> int:
    if moment.tzinfo is None:
        raise ValueError("naive datetimes are not allowed")
    return int(moment.timestamp())


class TickStore:
    """Recent ticks, so that what a symbol did over a time window can be looked up later."""

    def __init__(self, db: Database) -> None:
        self._engine = db.engine

    async def append(self, ticks: Sequence[Tick]) -> None:
        if not ticks:
            return
        async with self._engine.begin() as connection:
            await connection.execute(insert(ticks_table), [tick.model_dump() for tick in ticks])

    async def window(self, symbol: str, start: datetime, end: datetime) -> list[Tick]:
        """This symbol's ticks from `start` up to but not including `end`, oldest first."""
        statement = (
            select(*_FIELDS)
            .where(_t.symbol == symbol, _t.epoch >= _epoch(start), _t.epoch < _epoch(end))
            .order_by(_t.epoch, _t.seq)
        )
        async with self._engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [Tick(**row) for row in rows]

    async def summary(self, symbol: str, start: datetime, end: datetime) -> MarketWindow | None:
        """Range and movement over the window, or None if no tick was stored in it."""
        ticks = await self.window(symbol, start, end)
        if not ticks:
            return None
        first, last = ticks[0], ticks[-1]
        quotes = [tick.quote for tick in ticks]
        change = last.quote - first.quote
        return MarketWindow(
            symbol=symbol,
            first_epoch=first.epoch,
            last_epoch=last.epoch,
            tick_count=len(ticks),
            open=first.quote,
            close=last.quote,
            high=max(quotes),
            low=min(quotes),
            change=round(change, first.pip_size),
            change_pct=round(100 * change / first.quote, 4) if first.quote else 0.0,
            sources=sorted({tick.source for tick in ticks}),
        )

    async def prune(self, before_epoch: int) -> int:
        """Delete ticks older than `before_epoch`. Returns how many went."""
        async with self._engine.begin() as connection:
            result = await connection.execute(delete(ticks_table).where(_t.epoch < before_epoch))
        return result.rowcount

    async def count(self) -> int:
        async with self._engine.connect() as connection:
            return (
                await connection.execute(select(func.count()).select_from(ticks_table))
            ).scalar_one()
