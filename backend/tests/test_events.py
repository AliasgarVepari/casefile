from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.domain.events import (
    PAYLOAD_MODELS,
    DepositAttempt,
    Event,
    EventType,
    Login,
    TradeOpened,
    new_event,
)
from app.domain.ids import IdGenerator
from tests.helpers import FakeClock

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
LOGIN = {"device_fp": "dev_fp_8f2a11", "ip": "10.1.2.3", "country": "GB"}


def test_every_event_type_has_a_payload_model() -> None:
    assert set(PAYLOAD_MODELS) == set(EventType)


def test_new_event_fills_the_envelope_from_a_typed_payload(clock: FakeClock) -> None:
    event = new_event(IdGenerator(clock), "acc_000001", clock(), Login(**LOGIN))

    assert event.event_id.startswith("evt_")
    assert event.type is EventType.LOGIN
    assert event.account_id == "acc_000001"
    assert event.occurred_at == clock()
    assert event.payload == LOGIN
    assert event.data == Login(**LOGIN)


def test_payload_must_match_the_event_type() -> None:
    with pytest.raises(ValidationError):
        Event(
            event_id="evt_1",
            type=EventType.DEPOSIT_ATTEMPT,
            account_id="acc_000001",
            occurred_at=NOW,
            payload=LOGIN,
        )


def test_unknown_payload_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Event(
            event_id="evt_1",
            type=EventType.LOGIN,
            account_id="acc_000001",
            occurred_at=NOW,
            payload={**LOGIN, "card_number": "4111111111111111"},
        )


def test_timestamps_must_carry_a_timezone() -> None:
    with pytest.raises(ValidationError):
        Event(
            event_id="evt_1",
            type=EventType.LOGIN,
            account_id="acc_000001",
            occurred_at=datetime(2026, 1, 1, 12, 0),
            payload=LOGIN,
        )


def test_money_must_be_positive_and_is_kept_to_cents() -> None:
    with pytest.raises(ValidationError):
        DepositAttempt(amount=0, method="card", instrument_fp="card_fp_8f2a11", status="succeeded")

    deposit = DepositAttempt(
        amount=10.005001, method="card", instrument_fp="card_fp_8f2a11", status="succeeded"
    )
    assert deposit.amount == 10.01


def test_trade_direction_is_up_or_down() -> None:
    with pytest.raises(ValidationError):
        TradeOpened(
            trade_id="trd_1",
            symbol="R_50",
            direction="sideways",  # type: ignore[arg-type]
            stake=5,
            entry_quote=100.0,
            duration_s=10,
        )


def test_events_survive_a_json_round_trip(clock: FakeClock) -> None:
    event = new_event(IdGenerator(clock), "acc_000001", clock(), Login(**LOGIN))

    assert Event.model_validate_json(event.model_dump_json()) == event
