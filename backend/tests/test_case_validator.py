"""The case file validator: plain code that decides whether a model's case file can be shown.

Every finding must cite events that exist and belong to an account the case is about. Nothing
the model says is trusted until this passes.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.agent.validator import CaseValidator
from app.domain.accounts import Account, BehaviourProfile
from app.domain.events import DepositAttempt, Event, Login, WithdrawalRequested, new_event
from app.domain.flags import Flag, Severity
from app.domain.ids import IdGenerator
from app.store import AccountStore, Database, EventStore
from tests.helpers import FakeClock

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(tmp_path / "test.db")
    await database.create_schema()
    yield database
    await database.dispose()


def account(account_id: str) -> Account:
    return Account(
        account_id=account_id,
        display_name="Zib Fizzlewick",
        country="GB",
        signed_up_at=T0 - timedelta(days=30),
        home_ip="10.0.0.1",
        devices=("dev_fp_000001",),
        instruments=(),
        profile=BehaviourProfile.CASUAL,
    )


class World:
    """Two accounts: acc_a (the flagged one, with three events) and acc_b (one login)."""

    def __init__(self, events: list[Event]) -> None:
        self.deposit, self.login, self.withdrawal, self.other_login = events

    @property
    def flag(self) -> Flag:
        return Flag(
            flag_id="flg_1",
            rule_id="R1",
            account_ids=["acc_a"],
            triggering_event_ids=[self.deposit.event_id, self.withdrawal.event_id],
            severity=Severity.HIGH,
            reason="Deposited 500.00 and asked to withdraw 480.00 within 40 s.",
            created_at=T0 + timedelta(seconds=60),
        )

    def report(self, **changes: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "account_ids": ["acc_a"],
            "summary": "The account deposited and withdrew almost at once. It barely traded.",
            "timeline": [
                {
                    "time": self.deposit.occurred_at.isoformat(),
                    "description": "Card deposit of 500.00",
                    "event_ids": [self.deposit.event_id],
                },
                {
                    "time": self.withdrawal.occurred_at.isoformat(),
                    "description": "Withdrawal of 480.00 to an e-wallet",
                    "event_ids": [self.withdrawal.event_id],
                },
            ],
            "findings": [
                {
                    "claim": "Money left by a different method within a minute.",
                    "evidence_event_ids": [self.deposit.event_id, self.withdrawal.event_id],
                }
            ],
            "typology": "low_trade_cashout",
            "innocent_explanation": "A customer changing their mind; ruled out by the new method.",
            "confidence": 0.8,
            "recommended_action": "hold_withdrawal",
        }
        base.update(changes)
        return base


@pytest.fixture
async def world(db: Database, clock: FakeClock) -> World:
    ids = IdGenerator(clock)
    accounts = AccountStore(db)
    await accounts.upsert_many([account("acc_a"), account("acc_b")])

    def at(seconds: float, account_id: str, payload: Any) -> Event:
        return new_event(ids, account_id, T0 + timedelta(seconds=seconds), payload)

    events = [
        at(
            0,
            "acc_a",
            DepositAttempt(
                amount=500, method="card", instrument_fp="card_fp_1", status="succeeded"
            ),
        ),
        at(10, "acc_a", Login(device_fp="dev_fp_000001", ip="10.0.0.1", country="GB")),
        at(
            40,
            "acc_a",
            WithdrawalRequested(amount=480, method="ewallet", destination_fp="ewallet_fp_9"),
        ),
        at(20, "acc_b", Login(device_fp="dev_fp_000002", ip="10.0.0.2", country="GB")),
    ]
    await EventStore(db).append(events)
    return World(events)


@pytest.fixture
def validator(db: Database) -> CaseValidator:
    return CaseValidator(EventStore(db), AccountStore(db))


async def test_a_well_formed_case_file_passes(validator: CaseValidator, world: World) -> None:
    checked = await validator.check(world.report(), world.flag)

    assert checked.errors == []
    assert checked.report is not None
    assert checked.report.typology == "low_trade_cashout"
    assert checked.report.recommended_action == "hold_withdrawal"


async def test_an_event_id_that_does_not_exist_is_rejected(
    validator: CaseValidator, world: World
) -> None:
    report = world.report(
        findings=[{"claim": "Something happened.", "evidence_event_ids": ["evt_made_up"]}]
    )

    checked = await validator.check(report, world.flag)

    assert checked.report is None
    assert any("evt_made_up" in error and "does not exist" in error for error in checked.errors)


async def test_an_event_of_an_account_the_case_does_not_cite_is_rejected(
    validator: CaseValidator, world: World
) -> None:
    other = world.other_login.event_id
    report = world.report(findings=[{"claim": "A second login.", "evidence_event_ids": [other]}])

    checked = await validator.check(report, world.flag)

    assert checked.report is None
    assert any(other in error and "acc_b" in error for error in checked.errors)


async def test_citing_the_other_account_makes_its_events_acceptable(
    validator: CaseValidator, world: World
) -> None:
    report = world.report(
        account_ids=["acc_a", "acc_b"],
        findings=[
            {"claim": "A related login.", "evidence_event_ids": [world.other_login.event_id]}
        ],
    )

    checked = await validator.check(report, world.flag)

    assert checked.errors == []


async def test_timeline_event_ids_are_checked_as_well(
    validator: CaseValidator, world: World
) -> None:
    report = world.report()
    report["timeline"][0]["event_ids"] = ["evt_made_up"]

    checked = await validator.check(report, world.flag)

    assert checked.report is None
    assert any("evt_made_up" in error for error in checked.errors)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("typology", "money_laundering"),
        ("recommended_action", "freeze_everything"),
        ("confidence", 1.5),
    ],
)
async def test_values_outside_the_schema_are_rejected(
    validator: CaseValidator, world: World, field: str, value: Any
) -> None:
    checked = await validator.check(world.report(**{field: value}), world.flag)

    assert checked.report is None
    assert any(error.startswith(field) for error in checked.errors)


async def test_a_finding_without_evidence_is_rejected(
    validator: CaseValidator, world: World
) -> None:
    report = world.report(findings=[{"claim": "Trust me.", "evidence_event_ids": []}])

    checked = await validator.check(report, world.flag)

    assert checked.report is None
    assert any("evidence_event_ids" in error for error in checked.errors)


async def test_a_case_file_needs_at_least_one_finding(
    validator: CaseValidator, world: World
) -> None:
    checked = await validator.check(world.report(findings=[]), world.flag)

    assert checked.report is None
    assert any(error.startswith("findings") for error in checked.errors)


async def test_unknown_fields_are_rejected(validator: CaseValidator, world: World) -> None:
    checked = await validator.check(world.report(approved=True), world.flag)

    assert checked.report is None
    assert any("approved" in error for error in checked.errors)


async def test_an_account_that_does_not_exist_is_rejected(
    validator: CaseValidator, world: World
) -> None:
    checked = await validator.check(world.report(account_ids=["acc_a", "acc_ghost"]), world.flag)

    assert checked.report is None
    assert any("acc_ghost" in error for error in checked.errors)


async def test_the_case_must_be_about_a_flagged_account(
    validator: CaseValidator, world: World
) -> None:
    report = world.report(
        account_ids=["acc_b"],
        timeline=[
            {
                "time": world.other_login.occurred_at.isoformat(),
                "description": "Login",
                "event_ids": [world.other_login.event_id],
            }
        ],
        findings=[{"claim": "A login.", "evidence_event_ids": [world.other_login.event_id]}],
        recommended_action="monitor",
    )

    checked = await validator.check(report, world.flag)

    assert checked.report is None
    assert any("acc_a" in error for error in checked.errors)


async def test_holding_a_withdrawal_requires_citing_one(
    validator: CaseValidator, world: World
) -> None:
    report = world.report(
        timeline=[
            {
                "time": world.deposit.occurred_at.isoformat(),
                "description": "Deposit",
                "event_ids": [world.deposit.event_id],
            }
        ],
        findings=[{"claim": "A deposit.", "evidence_event_ids": [world.deposit.event_id]}],
    )

    checked = await validator.check(report, world.flag)

    assert checked.report is None
    assert any("hold_withdrawal" in error for error in checked.errors)


async def test_the_timeline_is_put_in_time_order(validator: CaseValidator, world: World) -> None:
    report = world.report()
    report["timeline"].reverse()

    checked = await validator.check(report, world.flag)

    assert checked.report is not None
    times = [entry.time for entry in checked.report.timeline]
    assert times == sorted(times)


async def test_a_time_without_a_zone_is_read_as_utc(validator: CaseValidator, world: World) -> None:
    report = world.report()
    report["timeline"][0]["time"] = "2026-01-01T12:00:00"

    checked = await validator.check(report, world.flag)

    assert checked.report is not None
    assert checked.report.timeline[0].time == T0


async def test_every_problem_is_reported_at_once(validator: CaseValidator, world: World) -> None:
    report = world.report(
        typology="money_laundering",
        findings=[{"claim": "Made up.", "evidence_event_ids": ["evt_made_up"]}],
    )

    checked = await validator.check(report, world.flag)

    # The schema error stops the event checks: they would be judged against a broken report.
    assert len(checked.errors) >= 1
    report = world.report(
        findings=[
            {"claim": "Made up.", "evidence_event_ids": ["evt_made_up"]},
            {"claim": "Other.", "evidence_event_ids": [world.other_login.event_id]},
        ]
    )
    checked = await validator.check(report, world.flag)
    assert len(checked.errors) == 2


async def test_cited_event_ids_lists_everything_the_report_points_at(
    validator: CaseValidator, world: World
) -> None:
    checked = await validator.check(world.report(), world.flag)

    assert checked.report is not None
    assert checked.report.cited_event_ids() == {world.deposit.event_id, world.withdrawal.event_id}
