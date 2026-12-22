"""Runs rules written in the rule language (`language.py`) beside R1 to R5.

Each event is turned into its field values once, when it arrives (so derived facts such as
new_destination describe that moment), and kept for the longest window any rule needs. When an
event of a rule's `on` type arrives, the rule measures the events of each group the event
belongs to and matches when every condition holds.
"""

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from app.detection.history import History, links_of
from app.detection.language import (
    Condition,
    Measure,
    RuleDefinition,
    Test,
    describe_measure,
)
from app.detection.rules import Candidate
from app.domain.events import Event, EventType
from app.domain.flags import Severity

Mode = Literal["live", "dry_run"]
Entry = tuple[Event, dict[str, Any]]

_SWEEP_EVERY = 500
_REASON_MAX_CHARS = 480
_EVIDENCE_MAX = 60


@dataclass(frozen=True)
class ActiveRule:
    rule_id: str
    version: int
    definition: RuleDefinition
    mode: Mode


def field_values(event: Event, history: History) -> dict[str, Any]:
    """What a rule can test on this event, as of now."""
    payload = event.payload
    who = event.account_id
    values: dict[str, Any] = {k: v for k, v in payload.items() if k != "display_name"}
    values["account"] = who
    profile = history.profiles.get(who)
    opened = history.opened.get(who)
    signed_up = (
        opened.occurred_at
        if opened is not None
        else (profile.signed_up_at if profile is not None else None)
    )
    values["account_age_s"] = (
        None if signed_up is None else max(0.0, (event.occurred_at - signed_up).total_seconds())
    )
    if event.type is EventType.LOGIN and profile is not None:
        values["new_device"] = payload["device_fp"] not in profile.devices
        values["new_ip"] = payload["ip"] != profile.home_ip
        values["new_country"] = payload["country"] != profile.country
    if event.type is EventType.WITHDRAWAL_REQUESTED:
        known = set(history.used_instruments.get(who, ()))
        if profile is not None:
            known |= {i.fingerprint for i in profile.instruments}
        values["new_destination"] = payload["destination_fp"] not in known
    return values


def passes(test: Test, values: dict[str, Any]) -> bool:
    have = values.get(test.field)
    if have is None:
        return False
    want = test.value
    match test.op:
        case "==":
            return bool(have == want)
        case "!=":
            return bool(have != want)
        case "in":
            return isinstance(want, list) and have in want
        case _:
            if isinstance(have, bool) or not isinstance(have, int | float):
                return False
            if isinstance(want, bool) or not isinstance(want, int | float):
                return False
            return _compare(float(have), test.op, float(want))


def _compare(left: float, op: str, right: float) -> bool:
    match op:
        case "<":
            return left < right
        case "<=":
            return left <= right
        case ">":
            return left > right
        case ">=":
            return left >= right
        case _:
            return abs(left - right) < 1e-9


def selected(entries: Iterable[Entry], measure: Measure) -> list[Entry]:
    return [
        (event, values)
        for event, values in entries
        if event.type is measure.event and all(passes(t, values) for t in measure.where)
    ]


def measured(entries: list[Entry], measure: Measure) -> float:
    chosen = selected(entries, measure)
    if measure.of == "count":
        return float(len(chosen))
    assert measure.field is not None
    if measure.of == "sum":
        return float(sum(float(values.get(measure.field) or 0.0) for _, values in chosen))
    found = {values.get(measure.field) for _, values in chosen}
    found.discard(None)
    return float(len(found))


def holds(condition: Condition, entries: list[Entry]) -> tuple[bool, float | None]:
    """Whether the condition holds over these events, and the value it compared."""
    value = measured(entries, condition.measure)
    if condition.per is not None:
        below = measured(entries, condition.per)
        if below == 0:
            return False, None
        value = value / below
    return _compare(value, condition.op, condition.value), value


class DataRules:
    def __init__(self, rules: Iterable[ActiveRule] = ()) -> None:
        self.rules: list[ActiveRule] = []
        self._by_account: dict[str, deque[Entry]] = {}
        self._by_symbol: dict[str, deque[Entry]] = {}
        self._all: deque[Entry] = deque()
        self._added = 0
        self._now: datetime | None = None
        self.set_rules(rules)

    def set_rules(self, rules: Iterable[ActiveRule]) -> None:
        self.rules = list(rules)
        self._uses_all = any(r.definition.group_by == "all" for r in self.rules)
        self._uses_symbol = any(r.definition.group_by == "symbol" for r in self.rules)
        if not self.rules:
            self._by_account.clear()
            self._by_symbol.clear()
            self._all.clear()

    @property
    def longest_window_s(self) -> float:
        return max((r.definition.window_s for r in self.rules), default=0.0)

    def add(self, event: Event, history: History) -> Entry | None:
        """Remember an event (after History has it, before it settles). None: no rules."""
        if not self.rules:
            return None
        entry: Entry = (event, field_values(event, history))
        if self._now is None or event.occurred_at > self._now:
            self._now = event.occurred_at
        cutoff = self._now - timedelta(seconds=self.longest_window_s)
        account = self._by_account.setdefault(event.account_id, deque())
        account.append(entry)
        _trim(account, cutoff)
        if self._uses_symbol and (symbol := event.payload.get("symbol")) is not None:
            trades = self._by_symbol.setdefault(symbol, deque())
            trades.append(entry)
            _trim(trades, cutoff)
        if self._uses_all:
            self._all.append(entry)
            _trim(self._all, cutoff)
        self._added += 1
        if self._added % _SWEEP_EVERY == 0:
            self._sweep(cutoff)
        return entry

    def check(self, entry: Entry, history: History) -> list[tuple[ActiveRule, Candidate]]:
        event = entry[0]
        found: list[tuple[ActiveRule, Candidate]] = []
        for rule in self.rules:
            definition = rule.definition
            if event.type is not definition.on:
                continue
            since = event.occurred_at - timedelta(seconds=definition.window_s)
            for entries in self._groups(event, definition, history, since):
                candidate = _match(rule, event, entries)
                if candidate is not None:
                    found.append((rule, candidate))
        return found

    def _groups(
        self, event: Event, definition: RuleDefinition, history: History, since: datetime
    ) -> list[list[Entry]]:
        group = definition.group_by
        if group == "account":
            return [_since(self._by_account.get(event.account_id, ()), since)]
        if group == "symbol":
            symbol = event.payload.get("symbol")
            return [] if symbol is None else [_since(self._by_symbol.get(symbol, ()), since)]
        if group == "all":
            return [_since(self._all, since)]
        own = [link for link in links_of(event) if link[0] == group]
        links = own or [link for link in history.links(event.account_id, since) if link[0] == group]
        groups: list[list[Entry]] = []
        for link in links:
            members = history.sharing(link, since)
            entries = [
                entry
                for member in members
                for entry in _since(self._by_account.get(member, ()), since)
            ]
            entries.sort(key=lambda entry: entry[0].occurred_at)
            groups.append(entries)
        return groups

    def _sweep(self, cutoff: datetime) -> None:
        for index in (self._by_account, self._by_symbol):
            for key in list(index):
                _trim(index[key], cutoff)
                if not index[key]:
                    del index[key]


def _since(entries: Iterable[Entry], since: datetime) -> list[Entry]:
    return [entry for entry in entries if entry[0].occurred_at >= since]


def _trim(entries: deque[Entry], cutoff: datetime) -> None:
    while entries and entries[0][0].occurred_at < cutoff:
        entries.popleft()


def _match(rule: ActiveRule, event: Event, entries: list[Entry]) -> Candidate | None:
    definition = rule.definition
    values: list[tuple[Condition, float | None]] = []
    for condition in definition.conditions:
        ok, value = holds(condition, entries)
        if not ok:
            return None
        values.append((condition, value))
    severity = definition.severity
    if definition.high_if and all(holds(c, entries)[0] for c in definition.high_if):
        severity = Severity.HIGH
    measures = [
        m
        for c in (*definition.conditions, *definition.high_if)
        for m in (c.measure, c.per)
        if m is not None
    ]
    evidence: dict[str, Event] = {}
    for measure in measures:
        for found, _ in selected(entries, measure):
            evidence[found.event_id] = found
    evidence[event.event_id] = event
    kept = sorted(evidence.values(), key=lambda e: e.occurred_at)[-_EVIDENCE_MAX:]
    if event not in kept:
        kept = [*kept[1:], event]
    accounts = sorted({e.account_id for e in kept})
    return Candidate(
        rule_id=rule.rule_id,
        account_ids=accounts,
        evidence=kept,
        severity=severity,
        reason=reason(definition, values),
    )


def reason(definition: RuleDefinition, values: list[tuple[Condition, float | None]]) -> str:
    """One plain sentence, built by code from the approved definition and what it measured."""
    parts = []
    for condition, value in values:
        left = describe_measure(condition.measure)
        if condition.per is not None:
            left = f"{left} per {describe_measure(condition.per)}"
        shown = "?" if value is None else f"{value:,.2f}".rstrip("0").rstrip(".")
        parts.append(f"{left}: {shown} (rule: {condition.op} {condition.value:g})")
    text = f"{definition.name}. " + "; ".join(parts) + "."
    if len(text) > _REASON_MAX_CHARS:
        text = text[: _REASON_MAX_CHARS - 1].rstrip() + "…"
    return text
