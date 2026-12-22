"""A flag's measurable features, computed by code from its triggering events and the accounts'
profiles. Past cases are compared on these, never on text."""

import math
from datetime import datetime

from app.domain.events import Event, EventType
from app.domain.flags import Flag
from app.store import AccountStore, EventStore

Features = dict[str, float]

# Kept on a log scale: their spread is wide, and a difference matters relative to their size.
LOG_SCALE = frozenset({"account_age_days", "amount", "span_s"})


def _instrument(event: Event) -> str | None:
    payload = event.payload
    return payload.get("instrument_fp") or payload.get("destination_fp")


async def flag_features(flag: Flag, events: EventStore, accounts: AccountStore) -> Features:
    found = sorted(await events.get_many(flag.triggering_event_ids), key=lambda e: e.occurred_at)
    profiles = {a: await accounts.get(a) for a in flag.account_ids}

    deposited = withdrawn = staked = 0.0
    failed = trades = bonuses = credentials = 0
    deposit_instruments: set[str] = set()
    instruments: set[str] = set()
    devices: set[str] = set()
    method_switch = new_device = new_country = 0.0
    withdrawals: list[Event] = []
    for event in found:
        payload = event.payload
        profile = profiles.get(event.account_id)
        if event.type is EventType.DEPOSIT_ATTEMPT:
            if payload["status"] == "succeeded":
                deposited += payload["amount"]
                deposit_instruments.add(payload["instrument_fp"])
            else:
                failed += 1
        elif event.type is EventType.WITHDRAWAL_REQUESTED:
            withdrawn += payload["amount"]
            withdrawals.append(event)
        elif event.type is EventType.TRADE_OPENED:
            trades += 1
            staked += payload["stake"]
        elif event.type is EventType.BONUS_CREDITED:
            bonuses += 1
        elif event.type is EventType.CREDENTIALS_CHANGED:
            credentials += 1
        if (instrument := _instrument(event)) is not None:
            instruments.add(instrument)
        if (device := payload.get("device_fp")) is not None:
            devices.add(device)
            if profile is not None and device not in profile.devices:
                new_device = 1.0
        abroad = profile is not None and payload.get("country", profile.country) != profile.country
        if event.type is EventType.LOGIN and abroad:
            new_country = 1.0
    for event in withdrawals:
        known = set(deposit_instruments)
        profile = profiles.get(event.account_id)
        if profile is not None:
            known |= {i.fingerprint for i in profile.instruments}
        if event.payload["destination_fp"] not in known or not deposit_instruments:
            method_switch = 1.0

    signed_up = [p.signed_up_at for p in profiles.values() if p is not None]
    # Up to the flag's last event, not the moment the flag was raised: that depends on how
    # quickly it was processed, and a replay must find the same past cases as its recording.
    as_of = found[-1].occurred_at if found else flag.created_at
    age_days = _days(as_of, min(signed_up)) if signed_up else 0.0
    span = (found[-1].occurred_at - found[0].occurred_at).total_seconds() if found else 0.0
    return {
        "accounts": float(len(flag.account_ids)),
        "account_age_days": age_days,
        "amount": max(deposited, withdrawn, staked),
        "severity": float(flag.severity.rank),
        "withdrawal_share": min(withdrawn / deposited, 10.0) if deposited else 0.0,
        "turnover": min(staked / deposited, 10.0) if deposited else 0.0,
        "trades": float(trades),
        "failed_deposits": float(failed),
        "bonuses": float(bonuses),
        "instruments": float(len(instruments)),
        "devices": float(len(devices)),
        "method_switch": method_switch,
        "new_device": new_device,
        "new_country": new_country,
        "credentials_changed": float(credentials),
        "span_s": span,
    }


def _days(later: datetime, earlier: datetime) -> float:
    return max(0.0, (later - earlier).total_seconds() / 86_400)


def scaled(name: str, value: float) -> float:
    """The value as features are compared: on a log scale for wide-ranging ones."""
    return math.log1p(max(value, 0.0)) if name in LOG_SCALE else value
