"""What the detector remembers: recent events per account, who used which device, address or
payment instrument, and a few long-lived facts. Old events are dropped as time moves on.

Time here is event time, never the wall clock, so a replay gives the same answers.
"""

from collections import deque
from collections.abc import Iterable
from datetime import datetime, timedelta

from app.domain.accounts import Account
from app.domain.events import Event, EventType

LinkKey = tuple[str, str]  # (kind, value), such as ("device", "dev_fp_8f2a11")

_SWEEP_EVERY = 500


def links_of(event: Event) -> list[LinkKey]:
    """The devices, addresses and payment instruments an event ties its account to."""
    p = event.payload
    if event.type in (EventType.ACCOUNT_OPENED, EventType.LOGIN):
        return [("device", p["device_fp"]), ("ip", p["ip"])]
    if event.type is EventType.DEPOSIT_ATTEMPT:
        return [("instrument", p["instrument_fp"])]
    if event.type is EventType.WITHDRAWAL_REQUESTED:
        return [("instrument", p["destination_fp"])]
    return []


class History:
    def __init__(self, keep_s: float) -> None:
        self.keep = timedelta(seconds=keep_s)
        self.now: datetime | None = None
        self.profiles: dict[str, Account] = {}
        # How each account first appeared, for accounts opened while the detector ran.
        self.opened: dict[str, Event] = {}
        # Instruments an account has deposited from or withdrawn to, for as long as it runs.
        self.used_instruments: dict[str, set[str]] = {}
        self._recent: dict[str, deque[Event]] = {}
        self._trades: deque[Event] = deque()
        self._links: dict[LinkKey, dict[str, list[Event]]] = {}
        self._added = 0

    # --- taking events in ---

    def add(self, event: Event) -> None:
        """Remember an event before the rules look at it."""
        if self.now is None or event.occurred_at > self.now:
            self.now = event.occurred_at
        self._recent.setdefault(event.account_id, deque()).append(event)
        if event.type is EventType.TRADE_OPENED:
            self._trades.append(event)
        if event.type is EventType.ACCOUNT_OPENED:
            self.opened.setdefault(event.account_id, event)
        for link in links_of(event):
            self._links.setdefault(link, {}).setdefault(event.account_id, []).append(event)
        self._added += 1
        self._trim(self._recent[event.account_id])
        self._trim(self._trades)
        if self._added % _SWEEP_EVERY == 0:
            self._sweep()

    def settle(self, event: Event) -> None:
        """Remember long-lived facts after the rules have looked, so an event never counts as
        history for itself (a withdrawal's destination is not 'used before' by that withdrawal)."""
        p = event.payload
        if event.type is EventType.DEPOSIT_ATTEMPT and p["status"] == "succeeded":
            self.used_instruments.setdefault(event.account_id, set()).add(p["instrument_fp"])
        elif event.type is EventType.WITHDRAWAL_REQUESTED:
            self.used_instruments.setdefault(event.account_id, set()).add(p["destination_fp"])

    def know(self, accounts: Iterable[Account]) -> None:
        for account in accounts:
            self.profiles[account.account_id] = account

    # --- looking things up ---

    def recent(self, account_id: str, types: Iterable[EventType], since: datetime) -> list[Event]:
        """This account's events of these types from `since` on, oldest first."""
        wanted = set(types)
        return [
            e
            for e in self._recent.get(account_id, ())
            if e.type in wanted and e.occurred_at >= since
        ]

    def trades_since(self, since: datetime) -> list[Event]:
        return [e for e in self._trades if e.occurred_at >= since]

    def links(self, account_id: str, since: datetime) -> list[LinkKey]:
        """What this account has been tied to since `since`."""
        found: dict[LinkKey, None] = {}
        for event in self.recent(account_id, _LINKING, since):
            found.update(dict.fromkeys(links_of(event)))
        return list(found)

    def sharing(self, link: LinkKey, since: datetime) -> dict[str, list[Event]]:
        """Accounts tied to this device, address or instrument since `since`, with the events
        that tie them, in the order they first appeared."""
        members: dict[str, list[Event]] = {}
        for account_id, events in self._links.get(link, {}).items():
            current = [e for e in events if e.occurred_at >= since]
            if current:
                members[account_id] = current
        return members

    def opened_since(self, account_id: str, since: datetime) -> Event | None:
        event = self.opened.get(account_id)
        return event if event is not None and event.occurred_at >= since else None

    def size(self) -> int:
        """Events held, counting each place one is kept."""
        linked = sum(len(v) for by_account in self._links.values() for v in by_account.values())
        return sum(len(d) for d in self._recent.values()) + len(self._trades) + linked

    # --- forgetting ---

    def _cutoff(self) -> datetime:
        assert self.now is not None
        return self.now - self.keep

    def _trim(self, events: deque[Event]) -> None:
        cutoff = self._cutoff()
        while events and events[0].occurred_at < cutoff:
            events.popleft()

    def _sweep(self) -> None:
        cutoff = self._cutoff()
        for account_id in list(self._recent):
            self._trim(self._recent[account_id])
            if not self._recent[account_id]:
                del self._recent[account_id]
        for link in list(self._links):
            by_account = self._links[link]
            for account_id in list(by_account):
                kept = [e for e in by_account[account_id] if e.occurred_at >= cutoff]
                if kept:
                    by_account[account_id] = kept
                else:
                    del by_account[account_id]
            if not by_account:
                del self._links[link]


_LINKING = (
    EventType.ACCOUNT_OPENED,
    EventType.LOGIN,
    EventType.DEPOSIT_ATTEMPT,
    EventType.WITHDRAWAL_REQUESTED,
)
