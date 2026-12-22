"""Rules as data (docs/design.md, section 7): the language new rules are written in, the code
that checks a definition, and the engine that runs it beside R1 to R5."""

import copy
from typing import Any

import pytest

from app.detection.language import (
    DefinitionRefused,
    check_definition,
    describe_definition,
)
from app.domain.flags import Severity
from app.simulator.scenarios.levels import LEVELS
from tests.rule_examples import FOR_SCENARIO, HEDGING_RING, ONE_WALLET, STRUCTURING, active
from tests.test_detection_scenarios import Watched

# --- checking a definition ---


@pytest.mark.parametrize("code", sorted(FOR_SCENARIO))
def test_each_example_rule_passes_the_check(code: str) -> None:
    definition = check_definition(FOR_SCENARIO[code])
    assert definition.name and definition.conditions


def _broken(**changes: Any) -> dict[str, Any]:
    raw = copy.deepcopy(STRUCTURING)
    raw.update(changes)
    return raw


def refused(raw: dict[str, Any]) -> str:
    with pytest.raises(DefinitionRefused) as caught:
        check_definition(raw)
    return str(caught.value)


def test_a_fingerprint_or_address_can_be_counted_but_never_tested() -> None:
    raw = _broken()
    raw["conditions"][0]["measure"]["where"] = [
        {"field": "destination_fp", "op": "==", "value": "wal_fp_1a2b3c"}
    ]
    assert "can be counted (distinct), not tested" in refused(raw)


def test_names_and_descriptions_never_carry_ids_or_addresses() -> None:
    assert "not an ID" in refused(_broken(name="Watch acc_01HZX9K2"))
    assert "not an ID" in refused(_broken(description="Logins from 203.0.113.7 only"))


def test_unknown_fields_wrong_kinds_and_bad_words_are_named() -> None:
    raw = _broken()
    raw["conditions"] = [
        {"measure": {"of": "sum", "event": "deposit_attempt", "field": "method"}, "op": ">=",
         "value": 1},
        {"measure": {"of": "count", "event": "deposit_attempt",
                     "where": [{"field": "colour", "op": "==", "value": "red"}]},
         "op": ">=", "value": 1},
        {"measure": {"of": "count", "event": "deposit_attempt",
                     "where": [{"field": "method", "op": "==", "value": "cash"}]},
         "op": ">=", "value": 1},
        {"measure": {"of": "count", "event": "withdrawal_requested",
                     "where": [{"field": "new_destination", "op": ">", "value": 1}]},
         "op": ">=", "value": 1},
    ]  # fmt: skip
    message = refused(raw)
    assert "only a number can be summed" in message
    assert "no field colour" in message
    assert "method is one of card, ewallet, bank_transfer, crypto" in message
    assert "new_destination is yes or no" in message


def test_the_shape_of_a_rule_is_bounded() -> None:
    assert "window_s" in refused(_broken(window_s=0))
    assert "window_s" in refused(_broken(window_s=86_400))
    assert "conditions: at least one" in refused(_broken(conditions=[]))
    assert "at most 6" in refused(_broken(conditions=STRUCTURING["conditions"] * 3))
    assert "no_fraud_found is not one" in refused(_broken(typology="no_fraud_found"))
    assert "typology" in refused(_broken(typology="tax_evasion"))
    assert "already grades every match high" in refused(
        _broken(high_if=STRUCTURING["conditions"][:1])
    )


def test_a_rule_must_measure_the_event_it_looks_on() -> None:
    message = refused(_broken(on="login"))
    assert "must measure login events" in message


def test_every_problem_is_reported_at_once() -> None:
    with pytest.raises(DefinitionRefused) as caught:
        check_definition(_broken(window_s=0, typology="no_fraud_found", name=""))
    assert len(caught.value.problems) >= 3


def test_a_rule_reads_in_plain_words() -> None:
    text = describe_definition(check_definition(STRUCTURING))
    assert text.startswith("On each withdrawal_requested event, looks at each account")
    assert "withdrawal_requested events ≥ 3" in text
    assert "(total amount of withdrawal_requested) / (total amount of deposit_attempt" in text


def test_names_and_descriptions_are_tidied() -> None:
    definition = check_definition(_broken(name="  Structured   cash-out "))
    assert definition.name == "Structured cash-out"


# --- running beside the rules ---


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("code", ["X2", "X3", "X4", "X5"])
def test_a_good_rule_catches_its_level_3_pattern_and_nothing_else(code: str, seed: int) -> None:
    watched = Watched(LEVELS[code], seed, data_rules=[active(FOR_SCENARIO[code])])

    mine = [f for f in watched.flags if f.rule_id == "N1" and f.status == "open"]
    assert mine, code
    assert all(set(f.account_ids) <= watched.accounts for f in mine)
    caught = set().union(*(f.account_ids for f in mine))
    assert len(caught) >= min(3, len(watched.accounts))
    assert all(f.severity is Severity.HIGH for f in mine)
    assert all(f.reason.startswith(check_definition(FOR_SCENARIO[code]).name) for f in mine)


def test_a_rule_too_loose_for_its_pattern_flags_bystanders() -> None:
    """The hedging ring hides in busy symbols: staking balance per symbol is not enough to
    single it out. A backtest is how a reviewer would see that."""
    watched = Watched(LEVELS["X1"], 0, data_rules=[active(HEDGING_RING)])

    mine = [f for f in watched.flags if f.rule_id == "N1"]
    assert any(set(f.account_ids) - watched.accounts for f in mine)


def test_a_rule_in_dry_run_raises_no_flag_but_records_what_it_would_have() -> None:
    watched = Watched(LEVELS["X2"], 0, data_rules=[active(STRUCTURING, mode="dry_run")])

    assert not [f for f in watched.flags if f.rule_id == "N1"]
    assert len(watched.dry_runs) == 1
    would = watched.dry_runs[0]
    assert would.flag_id.startswith("dry_")
    assert set(would.account_ids) == watched.accounts
    assert would.triggering_event_ids


def test_a_rule_switched_off_raises_nothing() -> None:
    assert [f for f in Watched("F1", 0).on_scenario() if f.rule_id == "R1"]
    assert not [f for f in Watched("F1", 0, switched_off=["R1"]).on_scenario() if f.rule_id == "R1"]
    off = Watched(LEVELS["X3"], 0, data_rules=[active(ONE_WALLET)], switched_off=["N1"])
    assert not [f for f in off.flags if f.rule_id == "N1"]


def test_flags_of_a_data_rule_cite_only_the_events_it_measured() -> None:
    watched = Watched(LEVELS["X2"], 1, data_rules=[active(STRUCTURING)])

    flag = next(f for f in watched.flags if f.rule_id == "N1")
    assert len(flag.triggering_event_ids) >= 4  # a deposit and three or more withdrawals
