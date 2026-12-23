"""The scorecard: rules and agent against the simulator's ground truth (brief, section 9)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.domain.cases import CaseFile, CaseReport, TraceEntry
from app.domain.flags import Flag, Severity
from app.scoring.scorecard import Pricing, score
from app.simulator.ground_truth import ScenarioRecord

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def run(
    run_id: str, code: str, accounts: list[str], start: float, end: float | None
) -> ScenarioRecord:
    fraud = code.startswith("F")
    typology = {
        "F1": "low_trade_cashout",
        "F2": "bonus_abuse",
        "F4": "card_testing",
    }.get(code, "no_fraud_found")
    return ScenarioRecord(
        run_id=run_id,
        scenario=code,  # type: ignore[arg-type]
        fraud=fraud,
        typology=typology,  # type: ignore[arg-type]
        origin="injected",
        account_ids=accounts,
        event_ids=[f"evt_{run_id}_last"],
        started_at=at(start),
        finished_at=None if end is None else at(end),
    )


def flag(
    flag_id: str,
    accounts: list[str],
    seconds: float,
    severity: Severity = Severity.HIGH,
    status: str = "open",
) -> Flag:
    return Flag(
        flag_id=flag_id,
        rule_id="R1",
        account_ids=accounts,
        triggering_event_ids=["evt_x"],
        severity=severity,
        reason="test",
        created_at=at(seconds),
        status=status,  # type: ignore[arg-type]
    )


def report(typology: str, action: str) -> CaseReport:
    return CaseReport.model_validate(
        {
            "account_ids": ["acc_1"],
            "summary": "s",
            "timeline": [{"time": T0.isoformat(), "description": "d", "event_ids": ["evt_x"]}],
            "findings": [{"claim": "c", "evidence_event_ids": ["evt_x"]}],
            "typology": typology,
            "innocent_explanation": "i",
            "confidence": 0.5,
            "recommended_action": action,
        }
    )


def model(tokens_in: int, tokens_out: int) -> TraceEntry:
    return TraceEntry(kind="model", name="m", input_tokens=tokens_in, output_tokens=tokens_out)


def valid(ok: bool) -> TraceEntry:
    return TraceEntry(kind="validation", name="submit_case_file", error=None if ok else "bad")


def case(
    the_flag: Flag,
    typology: str | None,
    action: str = "hold_withdrawal",
    *,
    finished: float | None = None,
    trace: list[TraceEntry] | None = None,
    status: str | None = None,
    mode: str = "live",
) -> CaseFile:
    has_report = typology is not None
    return CaseFile(
        case_id=f"case_{the_flag.flag_id}",
        flag=the_flag,
        status=status or ("awaiting_review" if has_report else "needs_manual"),  # type: ignore[arg-type]
        created_at=the_flag.created_at,
        updated_at=the_flag.created_at,
        mode=mode,  # type: ignore[arg-type]
        report=report(typology, action) if typology else None,
        trace=trace or [model(1000, 100), valid(True)],
        finished_at=None if finished is None else at(finished),
    )


RUNS = [
    run("f1", "F1", ["acc_1"], 0, 30),  # flagged, right typology
    run("f2", "F2", ["acc_2", "acc_3"], 100, 130),  # flagged, wrong typology
    run("f4", "F4", ["acc_4"], 200, 230),  # missed by the rules
    run("d1", "D1", ["acc_5"], 300, 330),  # flagged low, agent says monitor
    run("d4", "D4", ["acc_6"], 400, 430),  # flagged, agent wrongly holds
    run("f9", "F1", ["acc_9"], 500, None),  # still running: not scored yet
]
LAST_EVENT = {"f1": at(29), "f2": at(128), "f4": at(229), "d1": at(329), "d4": at(429)}

FLAGS = {
    "f1": flag("f1", ["acc_1"], 31),
    "f2_medium": flag("f2_medium", ["acc_2"], 110, Severity.MEDIUM, status="superseded"),
    "f2": flag("f2", ["acc_2", "acc_3"], 131),
    "d1": flag("d1", ["acc_5"], 331, Severity.LOW),
    "d4": flag("d4", ["acc_6"], 431, Severity.MEDIUM),
    "background": flag("background", ["acc_7"], 600, Severity.MEDIUM),
    "late": flag("late", ["acc_1"], 31 + 60),  # after the grace period: not the scenario's
}

CASES = [
    case(FLAGS["f1"], "low_trade_cashout", finished=40, trace=[model(2000, 300), valid(True)]),
    case(
        FLAGS["f2"],
        "card_testing",
        "restrict_account",
        finished=148,
        trace=[model(1000, 100), valid(False), model(500, 100), valid(True)],
        status="approved",
    ),
    case(FLAGS["d1"], "no_fraud_found", "monitor", finished=900),
    case(FLAGS["d4"], "card_testing", "hold_withdrawal", finished=440, status="rejected"),
    case(FLAGS["background"], None, trace=[model(100, 0)]),
]


def scored(**changes: Any):  # type: ignore[no-untyped-def]
    arguments: dict[str, Any] = {
        "runs": RUNS,
        "flags": list(FLAGS.values()),
        "cases": CASES,
        "last_event_at": LAST_EVENT,
        "pricing": Pricing(),
    }
    arguments.update(changes)
    return score(**arguments)


def test_counts_only_finished_runs() -> None:
    card = scored()

    assert (card.fraud_runs, card.look_alike_runs) == (3, 2)


def test_rule_recall_is_fraud_runs_with_any_flag_on_their_accounts() -> None:
    card = scored()

    # f1 and f2 flagged (f2 first as medium, later superseded by high), f4 missed.
    assert (card.rule_recall.hits, card.rule_recall.total) == (2, 3)
    assert card.rule_recall.value == pytest.approx(2 / 3)


def test_rule_precision_counts_standing_flags_that_point_at_fraud() -> None:
    card = scored()

    # Standing flags: f1, f2, d1, d4, background, late. Fraud: f1, f2.
    assert (card.rule_precision.hits, card.rule_precision.total) == (2, 6)
    # High flags: f1, f2, late.
    assert (card.high_flag_precision.hits, card.high_flag_precision.total) == (2, 3)


def test_a_flag_on_a_running_scenario_is_not_a_false_positive() -> None:
    card = scored(flags=[flag("now", ["acc_9"], 520)])

    assert (card.rule_precision.hits, card.rule_precision.total) == (1, 1)


def test_typology_accuracy_is_over_fraud_case_files_with_a_report() -> None:
    card = scored()

    assert (card.typology_accuracy.hits, card.typology_accuracy.total) == (1, 2)


def test_false_alarm_is_a_look_alike_case_recommending_more_than_monitor() -> None:
    card = scored()

    assert (card.false_alarm_rate.hits, card.false_alarm_rate.total) == (1, 2)


def test_first_pass_validation_counts_investigations_that_submitted() -> None:
    card = scored()

    # The background case never submitted; f2's first case file was rejected.
    assert (card.first_pass_valid.hits, card.first_pass_valid.total) == (3, 4)


def test_median_seconds_from_last_scenario_event_to_finished_case_file() -> None:
    card = scored()

    # Fraud runs only: f1 40 - 29 = 11 s, f2 148 - 128 = 20 s.
    assert card.timed_cases == 2
    assert card.median_seconds_to_case_file == pytest.approx(15.5)


def test_a_case_file_ready_before_the_last_event_counts_as_no_wait() -> None:
    # A rule can fire before the scenario's last event (f1's is at 29 s), so the case file can
    # be finished before it too. Nobody waited for it: 0 s, never a negative time.
    early = CASES[0].model_copy(update={"finished_at": at(16)})
    card = scored(cases=[early])

    assert card.timed_cases == 1
    assert card.median_seconds_to_case_file == 0


def test_recorded_runs_are_scored_but_not_timed() -> None:
    # A replay takes no model time, so timing it would say nothing about the model.
    replayed = CASES[0].model_copy(update={"mode": "recorded"})
    mixed = scored(cases=[replayed, CASES[1]])
    only = scored(cases=[replayed])

    assert mixed.typology_accuracy.total == 2
    assert mixed.timed_cases == 1
    assert mixed.median_seconds_to_case_file == pytest.approx(20)
    assert (only.timed_cases, only.median_seconds_to_case_file) == (0, None)


def test_tokens_and_cost_per_investigated_case() -> None:
    free = scored()
    paid = scored(pricing=Pricing(input_usd_per_million=1.0, output_usd_per_million=10.0))

    # Five investigated cases: 2300, 1700, 1100, 1100, 100 tokens.
    assert free.investigations == 5
    assert free.avg_tokens_per_case == pytest.approx(6300 / 5)
    assert free.avg_cost_per_case_usd == 0
    assert not free.priced
    # Input 5600 + output 700 over five cases.
    assert paid.avg_cost_per_case_usd == pytest.approx((5600 * 1.0 + 700 * 10.0) / 1e6 / 5)
    assert paid.priced
    assert free.agent_modes == {"live": 5}


def test_only_live_model_runs_cost_money() -> None:
    # A scripted or recorded case reads its turns from a script, not from the provider.
    cases = [
        CASES[0],  # live: 2000 in, 300 out
        CASES[1].model_copy(update={"mode": "recorded"}),
        CASES[2].model_copy(update={"mode": "scripted"}),
    ]
    prices = Pricing(input_usd_per_million=1.0, output_usd_per_million=10.0)
    card = scored(cases=cases, pricing=prices)

    assert card.investigations == 3
    assert card.avg_cost_per_case_usd == pytest.approx((2000 * 1.0 + 300 * 10.0) / 1e6 / 3)


def test_each_model_turn_is_priced_at_its_own_models_rates() -> None:
    # A visitor's key may be for another provider, whose model has other prices.
    other = CASES[1].model_copy(
        update={
            "trace": [
                e.model_copy(update={"name": "other-model"}) if e.kind == "model" else e
                for e in CASES[1].trace
            ]
        }
    )
    used_in = sum(e.input_tokens or 0 for e in other.trace if e.kind == "model")
    used_out = sum(e.output_tokens or 0 for e in other.trace if e.kind == "model")
    prices = Pricing(
        input_usd_per_million=1.0,
        output_usd_per_million=10.0,
        by_model={"other-model": (4.0, 20.0)},
    )
    card = scored(cases=[CASES[0], other], pricing=prices)

    assert used_in > 0 and used_out > 0
    assert card.avg_cost_per_case_usd == pytest.approx(
        ((2000 * 1.0 + 300 * 10.0) + (used_in * 4.0 + used_out * 20.0)) / 1e6 / 2
    )


def test_an_empty_world_has_no_rates() -> None:
    card = scored(runs=[], flags=[], cases=[], last_event_at={})

    assert card.rule_recall.value is None
    assert card.median_seconds_to_case_file is None
    assert card.avg_tokens_per_case is None
