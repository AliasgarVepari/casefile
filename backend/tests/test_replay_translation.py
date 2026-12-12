"""How a recorded turn is carried over to a new run: IDs, devices, addresses, instruments and
times, in structured fields and in the model's prose. Anything it cannot carry over stops the
replay rather than show something untrue."""

import pytest

from app.agent.llm.base import NotRecorded
from app.agent.llm.replay import _Translation, signature

RECORDED_FLAG = {
    "flag_id": "flg_OLD",
    "rule": "R1 low-trade cash-out",
    "severity": "high",
    "reason": "Deposited 500.00 by card, then withdrew 480.00 to ewallet 40s after depositing.",
    "account_ids": ["acc_000061"],
    "triggering_event_ids": ["evt_OLD1", "evt_OLD2"],
    "raised_at": "2026-06-01T09:00:40Z",
}
CURRENT_FLAG = {
    **RECORDED_FLAG,
    "flag_id": "flg_NEW",
    "account_ids": ["acc_000301"],
    "triggering_event_ids": ["evt_NEW1", "evt_NEW2"],
    "raised_at": "2026-12-12T14:30:10.250Z",
}


def translation() -> _Translation:
    t = _Translation(RECORDED_FLAG, CURRENT_FLAG)
    t.align(
        {
            "account_id": "acc_000061",
            "devices": ["dev_fp_aaaaaa"],
            "home_ip": "10.1.2.3",
            "signed_up_at": "2026-06-01T09:00:00Z",
            "transactions": [
                {"event_id": "evt_OLD1", "time": "2026-06-01T09:00:03.500000Z", "amount": 500.0}
            ],
        },
        {
            "account_id": "acc_000301",
            "devices": ["dev_fp_bbbbbb"],
            "home_ip": "10.1.9.9",
            "signed_up_at": "2026-12-12T14:29:30Z",
            "transactions": [
                {"event_id": "evt_NEW1", "time": "2026-12-12T14:29:33.500000Z", "amount": 500.0}
            ],
        },
        "get_transactions",
    )
    return t


def test_ids_devices_and_addresses_are_carried_over_in_fields_and_prose() -> None:
    t = translation()

    assert t.value({"account_id": "acc_000061", "event_ids": ["evt_OLD1", "evt_OLD2"]}) == {
        "account_id": "acc_000301",
        "event_ids": ["evt_NEW1", "evt_NEW2"],
    }
    assert t.text("acc_000061 logged in from dev_fp_aaaaaa at 10.1.2.3 (flag flg_OLD).") == (
        "acc_000301 logged in from dev_fp_bbbbbb at 10.1.9.9 (flag flg_NEW)."
    )


def test_times_move_with_the_run_whatever_their_format() -> None:
    t = translation()  # the run is 194 days, 5 h 29 min 30 s later

    assert t.text("2026-06-01T09:00:03.500000Z") == "2026-12-12T14:29:33.500000Z"
    assert t.text("2026-06-01T09:00:03+00:00") == "2026-12-12T14:29:33+00:00"
    assert t.text("Deposit at 09:00:03 UTC, withdrawal by 09:00:43, done by 09:01.") == (
        "Deposit at 14:29:33 UTC, withdrawal by 14:30:13, done by 14:30."
    )
    assert t.text("On 2026-06-01 the account") == "On 2026-12-12 the account"
    # Not times of day: left alone.
    assert t.text("a 3:1 ratio, a 75:40 split, 2.5x") == "a 3:1 ratio, a 75:40 split, 2.5x"


def test_amounts_and_other_words_are_left_as_recorded() -> None:
    t = translation()

    assert t.text("Withdrew 480.00 USD, 96% of the deposit, 40 s later.") == (
        "Withdrew 480.00 USD, 96% of the deposit, 40 s later."
    )


def test_an_id_this_run_never_showed_stops_the_replay() -> None:
    with pytest.raises(NotRecorded):
        translation().text("Also see evt_ELSEWHERE.")


def test_tool_results_that_differ_in_more_than_ids_and_times_stop_the_replay() -> None:
    t = _Translation(RECORDED_FLAG, CURRENT_FLAG)

    with pytest.raises(NotRecorded):
        t.align({"amount": 500.0}, {"amount": 505.0}, "get_transactions")
    with pytest.raises(NotRecorded):
        t.align({"rows": [1, 2]}, {"rows": [1, 2, 3]}, "get_transactions")
    with pytest.raises(NotRecorded):
        t.align({"name": "Zib Fizzlewick"}, {"name": "Quill Snorkelby"}, "get_account_profile")


def test_one_recorded_id_cannot_stand_for_two_new_ones() -> None:
    t = _Translation(RECORDED_FLAG, CURRENT_FLAG)

    with pytest.raises(NotRecorded):
        t.align({"account_id": "acc_000061"}, {"account_id": "acc_000999"}, "get_trades")


def test_a_flag_is_recognised_by_its_rule_severity_and_reason_without_ids_or_times() -> None:
    other_accounts = {**RECORDED_FLAG, "account_ids": ["acc_123456"], "flag_id": "flg_X"}
    other_amount = {**RECORDED_FLAG, "reason": RECORDED_FLAG["reason"].replace("500", "550")}

    assert signature(other_accounts) == signature(RECORDED_FLAG)
    assert signature(other_amount) != signature(RECORDED_FLAG)
    assert signature({**RECORDED_FLAG, "severity": "low"}) != signature(RECORDED_FLAG)
