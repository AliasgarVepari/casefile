"""R1 to R5. Each looks at the event that just arrived and the detector's history, and says
whether a pattern has just completed. Thresholds and windows come from `DetectionConfig`.

The rules are deliberately loose: each also catches the innocent behaviour that resembles its
pattern, and grades it lower. Telling the two apart for certain is the investigator's job.
"""

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.detection.config import DetectionConfig
from app.detection.history import History
from app.domain.events import Event, EventType
from app.domain.flags import BuiltinRuleId, Severity

E = EventType


@dataclass(frozen=True)
class Candidate:
    rule_id: str
    account_ids: list[str]
    evidence: list[Event]
    severity: Severity
    reason: str


def _graded(signs: int, of: int) -> Severity:
    """All warning signs present: high. Some: medium. None beyond the basic pattern: low."""
    if signs >= of:
        return Severity.HIGH
    return Severity.MEDIUM if signs else Severity.LOW


def _ago(event: Event, seconds: float) -> datetime:
    return event.occurred_at - timedelta(seconds=seconds)


def _money(amount: float) -> str:
    return f"{amount:,.2f} USD"


class LowTradeCashout:
    """R1: deposit, little trading, withdrawal soon after; worse if it leaves by another method."""

    rule_id: BuiltinRuleId = "R1"

    def check(self, event: Event, history: History, config: DetectionConfig) -> list[Candidate]:
        if event.type is not E.WITHDRAWAL_REQUESTED:
            return []
        who, since = event.account_id, _ago(event, config.r1_window_s)
        deposits = [
            e
            for e in history.recent(who, [E.DEPOSIT_ATTEMPT], since)
            if e.payload["status"] == "succeeded"
        ]
        deposited = sum(e.payload["amount"] for e in deposits)
        withdrawn = event.payload["amount"]
        if not deposited or withdrawn < config.r1_min_withdrawal_share * deposited:
            return []
        trades = history.recent(who, [E.TRADE_OPENED], since)
        turnover = sum(e.payload["stake"] for e in trades) / deposited
        if turnover >= config.r1_max_turnover:
            return []
        methods = sorted({e.payload["method"] for e in deposits})
        elsewhere = event.payload["method"] not in methods
        hardly_traded = turnover <= config.r1_low_turnover
        seconds = (event.occurred_at - deposits[0].occurred_at).total_seconds()
        reason = (
            f"Deposited {_money(deposited)} by {' and '.join(methods)}, staked {turnover:.0%} of "
            f"it in trades, then asked to withdraw {_money(withdrawn)} to "
            f"{event.payload['method']} {seconds:.0f}s after depositing."
        )
        return [
            Candidate(
                self.rule_id,
                [who],
                [*deposits, *trades, event],
                _graded(elsewhere + hardly_traded, of=2),
                reason,
            )
        ]


class LinkedNewAccounts:
    """R2: new accounts sharing a device, address or payment instrument; worst when a ring of
    them all collected a signup bonus."""

    rule_id: BuiltinRuleId = "R2"
    _TRIGGERS = (
        E.ACCOUNT_OPENED,
        E.LOGIN,
        E.DEPOSIT_ATTEMPT,
        E.WITHDRAWAL_REQUESTED,
        E.BONUS_CREDITED,
    )

    def check(self, event: Event, history: History, config: DetectionConfig) -> list[Candidate]:
        if event.type not in self._TRIGGERS:
            return []
        since = _ago(event, config.r2_window_s)
        found: list[Candidate] = []
        for link in history.links(event.account_id, since):
            members = history.sharing(link, since)
            if len(members) < config.r2_min_accounts:
                continue
            opened = [o for m in members if (o := history.opened_since(m, since)) is not None]
            if not opened:
                continue
            bonuses = [b for m in members for b in history.recent(m, [E.BONUS_CREDITED], since)]
            with_bonus = {b.account_id for b in bonuses}
            ring = config.r2_ring_size
            if len(members) >= ring and len(with_bonus) >= ring:
                severity = Severity.HIGH
            else:
                severity = Severity.MEDIUM if with_bonus else Severity.LOW
            kind = {"device": "device", "ip": "IP address", "instrument": "payment instrument"}
            reason = (
                f"{len(members)} accounts used the same {kind[link[0]]} within "
                f"{config.r2_window_s:.0f}s; {len(opened)} of them opened in that time and "
                f"{len(with_bonus)} collected a signup bonus."
            )
            linking = [e for events in members.values() for e in events]
            found.append(
                Candidate(
                    self.rule_id,
                    sorted(members),
                    [*linking, *opened, *bonuses],
                    severity,
                    reason,
                )
            )
        return found


class MirrorTrading:
    """R3: two accounts repeatedly taking opposite sides of the same trade, seconds apart."""

    rule_id: BuiltinRuleId = "R3"

    def __init__(self) -> None:
        self._pairs: dict[tuple[str, str], deque[tuple[Event, Event]]] = {}
        self._paired: dict[str, datetime] = {}

    def check(self, event: Event, history: History, config: DetectionConfig) -> list[Candidate]:
        if event.type is not E.TRADE_OPENED:
            return []
        self._forget(_ago(event, config.r3_pair_gap_s))
        mine = event.payload
        match = None
        for other in reversed(history.trades_since(_ago(event, config.r3_pair_gap_s))):
            theirs = other.payload
            if (
                other.account_id != event.account_id
                and other.event_id not in self._paired
                and theirs["symbol"] == mine["symbol"]
                and theirs["stake"] == mine["stake"]
                and theirs["direction"] != mine["direction"]
            ):
                match = other
                break
        if match is None:
            return []
        self._paired[match.event_id] = match.occurred_at
        self._paired[event.event_id] = event.occurred_at
        a, b = sorted((match.account_id, event.account_id))
        pairs = self._pairs.setdefault((a, b), deque())
        pairs.append((match, event))
        since = _ago(event, config.r3_window_s)
        while pairs and pairs[0][0].occurred_at < since:
            pairs.popleft()
        if len(pairs) < config.r3_min_pairs:
            return []
        reason = (
            f"{a} and {b} opened opposite trades on the same symbol with the same stake, "
            f"within {config.r3_pair_gap_s:g}s of each other, {len(pairs)} times in "
            f"{config.r3_window_s:.0f}s."
        )
        evidence = [e for pair in pairs for e in pair]
        return [Candidate(self.rule_id, [a, b], evidence, Severity.HIGH, reason)]

    def _forget(self, before: datetime) -> None:
        for event_id in [k for k, at in self._paired.items() if at < before]:
            del self._paired[event_id]


class CardTesting:
    """R4: failed deposits, then one that works; worst when the failures used many cards."""

    rule_id: BuiltinRuleId = "R4"

    def check(self, event: Event, history: History, config: DetectionConfig) -> list[Candidate]:
        if event.type is not E.DEPOSIT_ATTEMPT or event.payload["status"] != "succeeded":
            return []
        since = _ago(event, config.r4_window_s)
        failures = [
            e
            for e in history.recent(event.account_id, [E.DEPOSIT_ATTEMPT], since)
            if e.payload["status"] == "failed"
        ]
        if len(failures) < config.r4_min_failures:
            return []
        distinct = len({e.payload["instrument_fp"] for e in failures})
        if distinct >= config.r4_distinct_instruments:
            severity = Severity.HIGH
        else:
            severity = Severity.MEDIUM if distinct > 1 else Severity.LOW
        reason = (
            f"{len(failures)} deposits failed within {config.r4_window_s:.0f}s using "
            f"{distinct} different instrument{'s' if distinct > 1 else ''}, then one succeeded."
        )
        return [Candidate(self.rule_id, [event.account_id], [*failures, event], severity, reason)]


class AccountTakeover:
    """R5: a withdrawal soon after a login from an unfamiliar device or country; worse with
    changed credentials and a destination the account has never used."""

    rule_id: BuiltinRuleId = "R5"

    def check(self, event: Event, history: History, config: DetectionConfig) -> list[Candidate]:
        if event.type is not E.WITHDRAWAL_REQUESTED:
            return []
        who = event.account_id
        profile = history.profiles.get(who)
        opened = history.opened.get(who)
        if profile is None and opened is None:
            return []  # nothing to compare with
        devices = set(profile.devices) if profile else set()
        countries = {profile.country} if profile else set()
        known = {i.fingerprint for i in profile.instruments} if profile else set()
        if opened is not None:
            devices.add(opened.payload["device_fp"])
            countries.add(opened.payload["country"])
        strange = [
            login
            for login in history.recent(who, [E.LOGIN], _ago(event, config.r5_window_s))
            if login.payload["device_fp"] not in devices
            or login.payload["country"] not in countries
        ]
        if not strange:
            return []
        login = strange[-1]
        changes = history.recent(who, [E.CREDENTIALS_CHANGED], login.occurred_at)
        destination = event.payload["destination_fp"]
        somewhere_new = destination not in known | history.used_instruments.get(who, set())
        unfamiliar = []
        if login.payload["device_fp"] not in devices:
            unfamiliar.append("a new device")
        if login.payload["country"] not in countries:
            unfamiliar.append(f"a new country ({login.payload['country']})")
        seconds = (event.occurred_at - login.occurred_at).total_seconds()
        reason = (
            f"Logged in from {' and '.join(unfamiliar)}; {len(changes)} credential change"
            f"{'' if len(changes) == 1 else 's'}; withdrawal {seconds:.0f}s later to "
            f"{'a destination never used before' if somewhere_new else 'a known destination'}."
        )
        return [
            Candidate(
                self.rule_id,
                [who],
                [login, *changes, event],
                _graded(bool(changes) + somewhere_new, of=2),
                reason,
            )
        ]
