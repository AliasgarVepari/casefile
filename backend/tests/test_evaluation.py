"""`make eval`: seeded scenarios played into background traffic, detected and investigated
offline, then scored against ground truth."""

import pytest

from app.scoring.evaluate import EVAL_SEED, EvalConfig, evaluate, schedule, table

pytestmark = pytest.mark.anyio

SMALL = EvalConfig(seed=5, runs_per_scenario=1, warm_up_s=30, gap_s=15)


def test_the_default_run_plays_every_scenario_six_times_in_a_seeded_order() -> None:
    codes = schedule(EvalConfig())

    assert len(codes) == 54
    assert {code: codes.count(code) for code in set(codes)} == {
        code: 6 for code in ("F1", "F2", "F3", "F4", "F5", "D1", "D2", "D3", "D4")
    }
    assert codes == schedule(EvalConfig())
    assert codes != schedule(EvalConfig(seed=EVAL_SEED + 1))


async def test_a_small_evaluation_scores_every_scenario() -> None:
    result = await evaluate(SMALL)
    card = result.scorecard

    assert (card.fraud_runs, card.look_alike_runs) == (5, 4)
    assert card.rule_recall.value is not None and card.rule_recall.value >= 0.8
    assert card.investigations >= 5
    # The baseline restates the rule, so its case files always validate.
    assert card.first_pass_valid.value == 1
    assert card.agent_modes == {"scripted": card.investigations}
    assert result.agent == "rules-baseline"
    # Background traffic at the app's own pace (2 to 5 a second), plus the scenarios.
    assert 2 <= result.events / result.simulated_s <= 6


async def test_the_same_seed_gives_the_same_scores() -> None:
    first = (await evaluate(SMALL)).scorecard
    second = (await evaluate(SMALL)).scorecard

    timing = {"median_seconds_to_case_file"}  # includes real investigation time
    assert first.model_dump(exclude=timing) == second.model_dump(exclude=timing)


async def test_the_table_names_the_agent_and_every_metric() -> None:
    result = await evaluate(SMALL)

    text = table(result)

    assert "rules-baseline" in text
    assert f"seed {SMALL.seed}" in text
    for metric in (
        "Rule recall",
        "Rule precision",
        "Typology accuracy",
        "False-alarm rate",
        "First-pass validation",
        "Median seconds",
        "Tokens per case",
        "Cost per case",
    ):
        assert metric in text
