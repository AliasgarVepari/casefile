"""Keeps one world running and replaces it every few hours, or sooner once its database grows
past a limit, so a public demo never fills its disk or drifts into a stale state.

A reset stops the world (its stream tells each page why, and the page reloads), then starts a
new one on a fresh database. Things that belong to the server rather than the world are made
once and handed to every world: the daily budget of live investigations, the metrics, and the
inject limit (on the app). While the swap runs, routes answer 503 "the world is not running".
"""

import asyncio
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.config import Settings
from app.runtime import Runtime

log = logging.getLogger(__name__)


def database_bytes(path: Path) -> int:
    """The SQLite file with its write-ahead log and shared-memory file, if any."""
    total = 0
    for suffix in ("", "-wal", "-shm", "-journal"):
        part = path.with_name(path.name + suffix)
        if part.is_file():
            total += part.stat().st_size
    return total


def _hours(seconds: float) -> str:
    hours = seconds / 3600
    return f"{hours:g} hour" + ("" if hours == 1 else "s")


class WorldKeeper:
    """`state` is where routes find the running world (the app's `state`); `make` builds a
    new, unstarted one. `now` is a monotonic clock in seconds."""

    def __init__(
        self,
        state: Any,
        make: Callable[[], Runtime],
        settings: Settings,
        *,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._state = state
        self._make = make
        self._every_s = settings.world_reset_every_s
        self._max_bytes = settings.world_reset_db_mb * 1_000_000
        self._max_mb = settings.world_reset_db_mb
        self._check_s = settings.world_reset_check_s
        self._database = settings.database_path
        self._now = now
        self._started_at = 0.0
        self.resets = 0

    async def start(self) -> None:
        runtime = self._make()
        await runtime.start()
        self._started_at = self._now()
        self._state.runtime = runtime

    async def stop(self) -> None:
        runtime: Runtime | None = self._state.runtime
        self._state.runtime = None
        if runtime is not None:
            await runtime.stop()

    def due(self) -> str | None:
        """Why the world should be replaced now, or None."""
        if self._every_s > 0 and self._now() - self._started_at >= self._every_s:
            return f"the world resets every {_hours(self._every_s)}"
        if self._max_bytes > 0:
            size = database_bytes(self._database)
            if size >= self._max_bytes:
                return f"the database passed {self._max_mb:g} MB ({size / 1_000_000:.1f} MB)"
        return None

    async def reset(self, reason: str) -> None:
        old: Runtime | None = self._state.runtime
        if old is not None:
            old.ended_because = reason
            old.metrics.world_resets.inc()
        log.info("resetting the world: %s", reason)
        await self.stop()
        await self.start()
        self.resets += 1

    async def check(self) -> str | None:
        """Replace the world if it is due. Returns the reason, if it was replaced."""
        reason = self.due()
        if reason is not None:
            await self.reset(reason)
        return reason

    async def run(self) -> None:
        while True:
            await asyncio.sleep(self._check_s)
            try:
                await self.check()
            except Exception:
                # A failed reset leaves no world running; try again at the next check.
                log.exception("world reset failed")
                if self._state.runtime is None:
                    await asyncio.sleep(self._check_s)
                    await self.start()
