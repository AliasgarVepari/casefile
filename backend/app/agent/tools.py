"""The agent's tools. All of them only read, and all of them return the event IDs they show.

Results are compact JSON for the model, plus a one-line summary for the trace. Summaries are
written by this code and never repeat text from the world, such as display names, so the
trace stays safe to show as it is.
"""

from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agent.llm.base import ToolSpec
from app.agent.validator import schema_errors
from app.domain.cases import UtcTime
from app.domain.events import Event, EventType
from app.domain.flags import Flag
from app.learning.memory import MemoryLookup
from app.store import AccountStore, EventStore, TickStore
from app.store.events import PayloadField

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
LOGIN_LIMIT = 20
# Prices carry the exchange's clock and events this machine's. They can differ by a second or
# two, so market windows are widened a little on both sides.
MARKET_PADDING_S = 5
MAX_MARKET_WINDOW = timedelta(hours=24)
# Enough to show a link without flooding the model.
IDS_PER_LINK = 5
MAX_LINKS = 30

_MONEY = (
    EventType.DEPOSIT_ATTEMPT,
    EventType.BONUS_CREDITED,
    EventType.WITHDRAWAL_REQUESTED,
)
_ACCESS = (EventType.ACCOUNT_OPENED, EventType.LOGIN, EventType.CREDENTIALS_CHANGED)
# What counts as a shared identifier, by payload field.
_LINK_KIND: dict[PayloadField, str] = {
    "device_fp": "device",
    "ip": "ip",
    "instrument_fp": "instrument",
    "destination_fp": "instrument",
}
_KIND_ORDER = {"device": 0, "ip": 1, "instrument": 2}


class ToolError(Exception):
    """A bad call. The message goes back to the model so that it can correct itself."""


@dataclass(frozen=True)
class ToolOutput:
    data: dict[str, Any]
    summary: str


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _row(event: Event) -> dict[str, Any]:
    """An event as the model sees it: ID, time, type and the payload's non-empty fields."""
    row: dict[str, Any] = {"event_id": event.event_id, "time": iso(event.occurred_at)}
    row["type"] = event.type.value
    for name, value in event.payload.items():
        if value is not None and name != "currency":  # every amount is USD
            row[name] = value
    return row


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Account(_Args):
    account_id: str


class _History(_Account):
    since: UtcTime | None = None
    limit: int = Field(DEFAULT_LIMIT, ge=1)


class _Logins(_Account):
    limit: int = Field(LOGIN_LIMIT, ge=1)


class _Market(_Args):
    symbol: str
    start: UtcTime
    end: UtcTime


def _parse[A: _Args](model: type[A], arguments: dict[str, Any]) -> A:
    try:
        return model.model_validate(arguments)
    except ValidationError as error:
        raise ToolError("; ".join(schema_errors(error))) from error


def _object(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required}


_ACCOUNT_ID = {"type": "string", "description": "Account ID, such as acc_000123."}
_SINCE = {
    "type": "string",
    "description": "Optional. Only events at or after this time (ISO 8601, UTC).",
}


def _limit(default: int) -> dict[str, Any]:
    return {
        "type": "integer",
        "description": f"Optional. Most recent events to return (default {default}, "
        f"at most {MAX_LIMIT}).",
    }


SPECS = [
    ToolSpec(
        "get_account_profile",
        "What the platform knows about an account: display name, country, sign-up time, "
        "home IP, registered devices and payment instruments, and the event that opened it.",
        _object({"account_id": _ACCOUNT_ID}, ["account_id"]),
    ),
    ToolSpec(
        "get_transactions",
        "An account's deposits (including failed attempts), bonuses and withdrawals, "
        "oldest first, each with its event ID.",
        _object(
            {"account_id": _ACCOUNT_ID, "since": _SINCE, "limit": _limit(DEFAULT_LIMIT)},
            ["account_id"],
        ),
    ),
    ToolSpec(
        "get_trades",
        "An account's trades, oldest first: symbol, direction, stake, entry and exit quotes "
        "and payout, with the event IDs of the opening and the settlement.",
        _object(
            {"account_id": _ACCOUNT_ID, "since": _SINCE, "limit": _limit(DEFAULT_LIMIT)},
            ["account_id"],
        ),
    ),
    ToolSpec(
        "get_login_history",
        "An account's sign-up, logins and credential changes, oldest first: device, IP and "
        "country of each, with event IDs.",
        _object({"account_id": _ACCOUNT_ID, "limit": _limit(LOGIN_LIMIT)}, ["account_id"]),
    ),
    ToolSpec(
        "get_linked_accounts",
        "Other accounts that used the same device, IP address or payment instrument as this "
        "one, with the event IDs on both sides.",
        _object({"account_id": _ACCOUNT_ID}, ["account_id"]),
    ),
    ToolSpec(
        "get_market_context",
        "What a symbol's price did between two times: open, close, high, low and change, and "
        "whether the prices were live or simulated.",
        _object(
            {
                "symbol": {"type": "string", "description": "Symbol, such as R_50."},
                "start": {"type": "string", "description": "Window start (ISO 8601, UTC)."},
                "end": {"type": "string", "description": "Window end (ISO 8601, UTC)."},
            },
            ["symbol", "start", "end"],
        ),
    ),
]


MEMORY_TOOL = "find_similar_cases"
MEMORY_SPEC = ToolSpec(
    MEMORY_TOOL,
    "Past cases from the same rule that look most like this flag, best first: the features "
    "they were compared on, what the investigator concluded, and what the reviewer decided "
    "and why. Also counts the decisions among the closest past cases. Past cases are context, "
    "not evidence: they belong to earlier data and cannot be cited.",
    _object(
        {"flag_id": {"type": "string", "description": "The flag under investigation."}},
        ["flag_id"],
    ),
)


class InvestigationTools:
    def __init__(
        self,
        events: EventStore,
        accounts: AccountStore,
        ticks: TickStore,
        *,
        memory: MemoryLookup | None = None,
    ) -> None:
        """With `memory`, the investigator also gets the memory tool, and must use it."""
        self._events = events
        self._accounts = accounts
        self._ticks = ticks
        self._memory = memory
        self.specs = [*SPECS, MEMORY_SPEC] if memory is not None else list(SPECS)
        self._handlers: dict[str, Callable[[dict[str, Any]], Awaitable[ToolOutput]]] = {
            "get_account_profile": self._profile,
            "get_transactions": self._transactions,
            "get_trades": self._trades,
            "get_login_history": self._logins,
            "get_linked_accounts": self._linked,
            "get_market_context": self._market,
        }

    @property
    def has_memory(self) -> bool:
        return self._memory is not None

    async def call(
        self, name: str, arguments: dict[str, Any], *, flag: Flag | None = None
    ) -> ToolOutput:
        """`flag` is the one under investigation: the memory tool uses it as it is, since the
        flag store, which follows the bus on its own, may not have written it yet."""
        if name == MEMORY_TOOL and self._memory is not None:
            return await _similar_output(self._memory, arguments, flag)
        handler = self._handlers.get(name)
        if handler is None:
            raise ToolError(f"unknown tool {name}")
        return await handler(arguments)

    async def _known(self, account_id: str) -> None:
        if await self._accounts.get(account_id) is None:
            raise ToolError(f"account {account_id} does not exist")

    async def _recent(
        self, account_id: str, types: tuple[EventType, ...], since: datetime | None, limit: int
    ) -> tuple[list[Event], bool]:
        limit = min(limit, MAX_LIMIT)
        events = await self._events.query(
            account_id=account_id, types=types, since=since, limit=limit + 1
        )
        return events[-limit:], len(events) > limit

    async def _profile(self, arguments: dict[str, Any]) -> ToolOutput:
        args = _parse(_Account, arguments)
        account = await self._accounts.get(args.account_id)
        if account is None:
            raise ToolError(f"account {args.account_id} does not exist")
        opened = await self._events.query(
            account_id=account.account_id, types=[EventType.ACCOUNT_OPENED], limit=1
        )
        data = {
            "account_id": account.account_id,
            "display_name": account.display_name,
            "country": account.country,
            "signed_up_at": iso(account.signed_up_at),
            "home_ip": account.home_ip,
            "devices": list(account.devices),
            "instruments": [i.model_dump() for i in account.instruments],
            "opened_event_id": opened[0].event_id if opened else None,
        }
        return ToolOutput(
            data, f"profile of {account.account_id}, signed up {data['signed_up_at']}"
        )

    async def _transactions(self, arguments: dict[str, Any]) -> ToolOutput:
        args = _parse(_History, arguments)
        await self._known(args.account_id)
        events, truncated = await self._recent(args.account_id, _MONEY, args.since, args.limit)
        rows = [_row(event) for event in events]
        totals = {"deposited": 0.0, "bonuses": 0.0, "withdrawals_requested": 0.0}
        for row in rows:
            if row["type"] == EventType.DEPOSIT_ATTEMPT and row["status"] == "succeeded":
                totals["deposited"] += row["amount"]
            elif row["type"] == EventType.BONUS_CREDITED:
                totals["bonuses"] += row["amount"]
            elif row["type"] == EventType.WITHDRAWAL_REQUESTED:
                totals["withdrawals_requested"] += row["amount"]
        totals = {name: round(value, 2) for name, value in totals.items()}
        data = {
            "account_id": args.account_id,
            "transactions": rows,
            "totals": totals,
            "truncated": truncated,
        }
        summary = (
            f"{len(rows)} transactions: deposited {totals['deposited']:.2f}, "
            f"withdrawals {totals['withdrawals_requested']:.2f}"
        )
        return ToolOutput(data, summary)

    async def _trades(self, arguments: dict[str, Any]) -> ToolOutput:
        args = _parse(_History, arguments)
        await self._known(args.account_id)
        opened, truncated = await self._recent(
            args.account_id, (EventType.TRADE_OPENED,), args.since, args.limit
        )
        settled: dict[str, Event] = {}
        if opened:
            for event in await self._events.query(
                account_id=args.account_id,
                types=[EventType.TRADE_SETTLED],
                since=opened[0].occurred_at,
                limit=10 * MAX_LIMIT,
            ):
                settled[event.payload["opened_event_id"]] = event
        trades = []
        for event in opened:
            p = event.payload
            close = settled.get(event.event_id)
            trades.append(
                {
                    "trade_id": p["trade_id"],
                    "symbol": p["symbol"],
                    "direction": p["direction"],
                    "stake": p["stake"],
                    "entry_quote": p["entry_quote"],
                    "duration_s": p["duration_s"],
                    "opened_at": iso(event.occurred_at),
                    "opened_event_id": event.event_id,
                    "settled_at": iso(close.occurred_at) if close else None,
                    "settled_event_id": close.event_id if close else None,
                    "exit_quote": close.payload["exit_quote"] if close else None,
                    "payout": close.payload["payout"] if close else None,
                }
            )
        staked = round(sum(t["stake"] for t in trades), 2)
        paid = round(sum(t["payout"] or 0 for t in trades), 2)
        data = {
            "account_id": args.account_id,
            "trades": trades,
            "total_staked": staked,
            "total_paid_out": paid,
            "truncated": truncated,
        }
        return ToolOutput(data, f"{len(trades)} trades, staked {staked:.2f}, paid {paid:.2f}")

    async def _logins(self, arguments: dict[str, Any]) -> ToolOutput:
        args = _parse(_Logins, arguments)
        await self._known(args.account_id)
        events, truncated = await self._recent(args.account_id, _ACCESS, None, args.limit)
        rows = [_row(event) for event in events]
        devices = {row["device_fp"] for row in rows}
        data = {"account_id": args.account_id, "logins": rows, "truncated": truncated}
        return ToolOutput(data, f"{len(rows)} access events from {len(devices)} devices")

    async def _linked(self, arguments: dict[str, Any]) -> ToolOutput:
        args = _parse(_Account, arguments)
        await self._known(args.account_id)
        mine = await self._events.query(
            account_id=args.account_id, types=[*_ACCESS, *_MONEY], limit=500
        )
        own: dict[tuple[str, str], list[str]] = defaultdict(list)
        for event in mine:
            for name, kind in _LINK_KIND.items():
                if value := event.payload.get(name):
                    own[(kind, value)].append(event.event_id)

        theirs: dict[tuple[str, str, str], list[str]] = defaultdict(list)
        others = await self._events.with_values(
            list(_LINK_KIND),
            {value for _, value in own},
            exclude_account=args.account_id,
            limit=2000,
        )
        for event in others:
            for name, kind in _LINK_KIND.items():
                value = event.payload.get(name)
                if value and (kind, value) in own:
                    theirs[(event.account_id, kind, value)].append(event.event_id)

        keys = sorted(theirs, key=lambda k: (k[0], _KIND_ORDER[k[1]], k[2]))
        links = []
        for account_id, kind, value in keys[:MAX_LINKS]:
            links.append(
                {
                    "account_id": account_id,
                    "shared": kind,
                    "value": value,
                    "their_event_ids": theirs[(account_id, kind, value)][:IDS_PER_LINK],
                    "own_event_ids": own[(kind, value)][:IDS_PER_LINK],
                }
            )
        data = {"account_id": args.account_id, "links": links, "truncated": len(keys) > MAX_LINKS}
        accounts = len({link["account_id"] for link in links})
        summary = f"{accounts} linked accounts" if links else "no linked accounts"
        return ToolOutput(data, summary)

    async def _market(self, arguments: dict[str, Any]) -> ToolOutput:
        args = _parse(_Market, arguments)
        if args.end < args.start:
            raise ToolError("end: must not be before start")
        if args.end - args.start > MAX_MARKET_WINDOW:
            raise ToolError("end: the window can be at most 24 hours long")
        pad = timedelta(seconds=MARKET_PADDING_S)
        window = await self._ticks.summary(args.symbol, args.start - pad, args.end + pad)
        data: dict[str, Any] = {
            "symbol": args.symbol,
            "start": iso(args.start),
            "end": iso(args.end),
            "padded_by_s": MARKET_PADDING_S,
        }
        if window is None:
            data["tick_count"] = 0
            return ToolOutput(data, f"no prices for {args.symbol} in this window")
        data.update(window.model_dump())
        sources = " and ".join(window.sources)
        summary = (
            f"{args.symbol}: {window.tick_count} ticks ({sources} prices), "
            f"change {window.change_pct:+.2f}%"
        )
        return ToolOutput(data, summary)


class _SimilarArgs(_Args):
    flag_id: str


async def _similar_output(
    memory: MemoryLookup, arguments: dict[str, Any], current: Flag | None
) -> ToolOutput:
    args = _parse(_SimilarArgs, arguments)
    found = await memory.similar_to(args.flag_id, current=current)
    if found is None:
        raise ToolError(f"flag {args.flag_id} does not exist")
    cases = [
        {
            "case_id": m.record.case_id,
            "similarity": round(m.score, 3),
            "severity": m.record.severity.value,
            "flag_reason": m.record.flag_reason,
            "features": {k: round(v, 3) for k, v in sorted(m.record.features.items())},
            "investigator_typology": m.record.typology,
            "investigator_action": m.record.recommended_action,
            "investigator_confidence": m.record.confidence,
            "reviewer_decision": m.record.decision,
            "reviewer_reason": m.record.reason,
            "reviewed_by": m.record.reviewer,
        }
        for m in found.matches
    ]
    plural = "" if len(cases) == 1 else "s"
    return ToolOutput(
        {
            "similar_cases": cases,
            "closest_counted": found.counted,
            "approved": found.approved,
            "rejected": found.rejected,
            "undecided": found.undecided,
        },
        f"{len(cases)} similar past case{plural}: {found.approved} approved, "
        f"{found.rejected} rejected, {found.undecided} undecided",
    )
