"""Recorded scenario runs, played again exactly (owner's decision, 12 Dec 2026).

A recorded investigation can only be replayed onto the events it was recorded with: amounts,
counts and payouts change every time a scenario is generated. So in replay mode a scenario is
not generated but played back from a recording: the same accounts (with new IDs), the same
events at the same offsets from the start (with new IDs and times), the same payloads. The
investigation recorded with it then finds exactly what it found before.

The accounts are private to the replay: background traffic and other scenarios never touch
them, so their history stays what was recorded. Devices, IP addresses and payment instruments
are swapped for new ones (consistently, so what was shared stays shared), or two replays of
the same recording would look linked to each other. Market prices are not replayed: a trade keeps
its recorded quotes and payout, whatever the ticker shows now.

Recordings are made by `make record` (`app.scoring.record`) and live in `recorded/`, one file
per scenario code. The agent has its own half of each recording and never reads this one.
"""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.domain.accounts import Account
from app.domain.events import PAYLOAD_MODELS, Event, EventType, new_event
from app.domain.ids import IdGenerator
from app.simulator.ground_truth import ScenarioCode
from app.simulator.population import COUNTRIES, AccountFactory
from app.simulator.scenarios.script import Script

DIRECTORY = Path(__file__).with_name("recorded")


class RecordedAccount(BaseModel):
    model_config = ConfigDict(frozen=True)

    account: Account
    # Sign-up time relative to the scenario's start (negative for an established account).
    signed_up_offset_s: float
    # Opened during the scenario (its account_opened event announces it), or already there.
    opened_by_scenario: bool


class RecordedEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_id: str
    offset_s: float
    account_id: str
    type: EventType
    payload: dict[str, Any]


class RecordedScenario(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: ScenarioCode
    recorded_at: datetime
    model: str
    accounts: list[RecordedAccount]
    events: list[RecordedEvent]
    # The agent's half: the files in app/agent/recordings recorded with this run. Only the
    # recorder reads this, to replace them when the scenario is recorded again.
    investigations: list[str] = []

    @classmethod
    def capture(
        cls, script: Script, *, existing: set[str], model: str, recorded_at: datetime
    ) -> "RecordedScenario":
        """A finished run, as a recording. `existing` names the accounts that were there
        before it started."""
        accounts = [
            RecordedAccount(
                account=script.world.states[account_id].account,
                signed_up_offset_s=(
                    script.world.states[account_id].account.signed_up_at - script.start
                ).total_seconds(),
                opened_by_scenario=account_id not in existing,
            )
            for account_id in script.account_ids
        ]
        events = [
            RecordedEvent(
                event_id=event.event_id,
                offset_s=(event.occurred_at - script.start).total_seconds(),
                account_id=event.account_id,
                type=event.type,
                payload=event.payload,
            )
            for event in script.events
        ]
        return cls(
            code=script.spec.code,
            recorded_at=recorded_at,
            model=model,
            accounts=accounts,
            events=events,
        )


def load(directory: Path = DIRECTORY) -> dict[str, RecordedScenario]:
    """Every recording in the directory, by scenario code."""
    found: dict[str, RecordedScenario] = {}
    if not directory.is_dir():
        return found
    for path in sorted(directory.glob("*.json")):
        recording = RecordedScenario.model_validate_json(path.read_text())
        found[recording.code] = recording
    return found


# Payload fields that identify a device, an address or a payment instrument.
_IDENTIFIERS = ("device_fp", "ip", "instrument_fp", "destination_fp")


class _Swaps:
    """New devices, addresses and instruments for one replay, the same old value always
    getting the same new one."""

    def __init__(self, factory: AccountFactory) -> None:
        self._factory = factory
        self._new: dict[str, str] = {}

    def __call__(self, old: str) -> str:
        if old not in self._new:
            if old.count(".") == 3:  # an address: 10.<country index + 1>.x.y
                country = COUNTRIES[int(old.split(".")[1]) - 1]
                self._new[old] = self._factory.address(country)
            else:  # a fingerprint such as card_fp_8f2a11
                self._new[old] = self._factory.fingerprint(old.rsplit("_fp_", 1)[0])
        return self._new[old]

    def account(self, account: Account) -> dict[str, Any]:
        return {
            "home_ip": self(account.home_ip),
            "devices": tuple(self(device) for device in account.devices),
            "instruments": tuple(
                instrument.model_copy(update={"fingerprint": self(instrument.fingerprint)})
                for instrument in account.instruments
            ),
        }


def replay(script: Script, recording: RecordedScenario, ids: IdGenerator) -> None:
    """Register the recording's events as the script's steps, on new accounts."""
    world = script.world
    swap = _Swaps(world.factory)
    # New IDs in the same order as the old ones: rules list accounts sorted by ID.
    old_ids = sorted(r.account.account_id for r in recording.accounts)
    new_ids = {old: world.factory.new_id() for old in old_ids}
    copies: dict[str, Account] = {}
    for recorded in recording.accounts:
        new_id = new_ids[recorded.account.account_id]
        copies[new_id] = recorded.account.model_copy(
            update={
                "account_id": new_id,
                "signed_up_at": script.start + timedelta(seconds=recorded.signed_up_offset_s),
                **swap.account(recorded.account),
            }
        )
        script.account_ids.append(new_id)
        if not recorded.opened_by_scenario:
            world.add(copies[new_id], private=True)

    event_ids: dict[str, str] = {}
    trade_ids: dict[str, str] = {}

    def remapped(payload: dict[str, Any]) -> dict[str, Any]:
        changed = dict(payload)
        if "trade_id" in changed:
            old = changed["trade_id"]
            changed["trade_id"] = trade_ids.setdefault(old, ids.new("trd"))
        if "opened_event_id" in changed:
            changed["opened_event_id"] = event_ids[changed["opened_event_id"]]
        for name in _IDENTIFIERS:
            if changed.get(name):
                changed[name] = swap(changed[name])
        return changed

    for recorded_event in recording.events:

        def step(_now: datetime, recorded_event: RecordedEvent = recorded_event) -> Event:
            account_id = new_ids[recorded_event.account_id]
            if recorded_event.type is EventType.ACCOUNT_OPENED:
                world.add(copies[account_id], private=True)
            due = script.start + timedelta(seconds=recorded_event.offset_s)
            payload = PAYLOAD_MODELS[recorded_event.type](**remapped(recorded_event.payload))
            event = new_event(ids, account_id, due, payload)
            event_ids[recorded_event.event_id] = event.event_id
            return event

        script.at(recorded_event.offset_s, step)
