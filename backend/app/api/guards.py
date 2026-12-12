"""Guards for a public demo (brief, section 12).

Injections are limited per visitor (one every `per_ip_interval_s`) and overall (at most
`per_minute` in any 60 s). Only injections that went ahead count: a refused one does not use up
the visitor's turn. Zero turns a limit off. The state lives with the app, so a world reset does
not clear it.

Visitors are told apart by the address the connection comes from. Behind a proxy that is the
proxy's address; trusting a forwarded header has to wait until the hosting is chosen (M10).
"""

import time
from collections import deque
from collections.abc import Callable

WINDOW_S = 60.0


class InjectLimit:
    def __init__(
        self,
        *,
        per_ip_interval_s: float,
        per_minute: int,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self.per_ip_interval_s = per_ip_interval_s
        self._per_minute = per_minute
        self._now = now
        self._last: dict[str, float] = {}
        self._recent: deque[float] = deque()

    @property
    def visitors(self) -> int:
        return len(self._last)

    def _forget(self, now: float) -> None:
        while self._recent and self._recent[0] <= now - WINDOW_S:
            self._recent.popleft()
        keep_for = max(self.per_ip_interval_s, WINDOW_S)
        self._last = {ip: at for ip, at in self._last.items() if at > now - keep_for}

    def wait(self, ip: str) -> float | None:
        """Seconds until this visitor may inject, or None if they may now."""
        now = self._now()
        self._forget(now)
        waits = []
        last = self._last.get(ip)
        if self.per_ip_interval_s > 0 and last is not None:
            waits.append(last + self.per_ip_interval_s - now)
        if self._per_minute > 0 and len(self._recent) >= self._per_minute:
            waits.append(self._recent[-self._per_minute] + WINDOW_S - now)
        longest = max(waits, default=0.0)
        return longest if longest > 0 else None

    def record(self, ip: str) -> None:
        now = self._now()
        self._last[ip] = now
        self._recent.append(now)
