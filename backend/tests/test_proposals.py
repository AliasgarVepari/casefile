"""AI rule proposals (docs/design.md, section 7): a round reads the collected data through tools,
tests rules against it and submits a proposal; code checks and backtests every change; earlier
proposals still waiting are merged into the new one, with conflicts stated; a person decides
each change. The tests may read the answers; the proposer never does."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.agent.llm.base import ModelTurn, ToolResult
from app.agent.llm.fake import Request, ScriptedLLM, call, say
from app.detection.config import DetectionConfig
from app.learning.backtest import Backtester, Setup
from app.learning.changes import ChangeLog
from app.learning.collected import CollectedData
from app.learning.db import learning_engine
from app.learning.proposals import (
    SYSTEM,
    Proposal,
    ProposalStore,
    RoundBusy,
    RoundContext,
    Schedule,
    find_conflicts,
    round_due_in,
    run_round,
)
from app.learning.rules import RuleStore
from app.simulator.scenarios.levels import LEVELS
from tests.collected_support import Played, collected_from
from tests.rule_examples import FOR_SCENARIO, STRUCTURING

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)


def results(request: Request, name: str) -> list[dict[str, Any]]:
    return [i.content for i in request.history if isinstance(i, ToolResult) and i.name == name]


def proposing(*changes: dict[str, Any], explore: bool = True) -> Any:
    """A proposer that looks around, tests what it proposes, then submits it."""

    def policy(request: Request) -> ModelTurn:
        assert request.system == SYSTEM
        if explore and not results(request, "overview"):
            return call("overview")
        if explore and not results(request, "find_groups"):
            return call("find_groups", group_by="account", event="withdrawal_requested",
                        window_s=60, min_events=3)  # fmt: skip
        tested = len(results(request, "test_rule"))
        rules = [c for c in changes if c["kind"] == "new_rule"]
        if tested < len(rules):
            return call("test_rule", definition=rules[tested]["definition"])
        return call("submit_proposal", summary="Found a pattern the rules miss.",
                    changes=list(changes))  # fmt: skip

    return policy


def new_rule(definition: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "new_rule", "reasoning": "Groups like this one go unflagged.",
            "definition": definition}  # fmt: skip


async def stores(path: Path) -> tuple[RuleStore, ProposalStore]:
    engine = learning_engine(path)
    changes = ChangeLog(engine)
    rules = RuleStore(engine, changes)
    proposals = ProposalStore(engine, changes)
    for store in (changes, rules, proposals):
        await store.create_schema()
    await rules.load(DetectionConfig())
    return rules, proposals


async def a_round(
    tmp: Path,
    collected: CollectedData,
    llm: ScriptedLLM | None,
    *,
    config: DetectionConfig | None = None,
) -> tuple[Proposal, ProposalStore]:
    rules, proposals = await stores(tmp / "learning.db")
    proposal = await _round(collected, rules, proposals, llm, config or DetectionConfig())
    return proposal, proposals


async def _round(
    collected: CollectedData,
    rules: RuleStore,
    proposals: ProposalStore,
    llm: ScriptedLLM | None,
    config: DetectionConfig,
) -> Proposal:
    async def gather() -> RoundContext:
        return RoundContext(
            collected=collected,
            backtester=Backtester(collected),
            rules=rules,
            setup=Setup(config),
            memory=[],
            waiting=await proposals.waiting(),
            threshold_range=lambda _: (0.0, 3_600.0),
        )

    return await run_round(
        "manual",
        lambda: (llm, None if llm else "no model key is configured"),
        gather,
        proposals,
        clock=lambda: NOW,
        totals=await collected.totals(),
    )


# --- the milestone: a level 3 pattern proposed as a rule, caught by its backtest ---


@pytest.mark.parametrize("code", ["X2", "X3", "X4", "X5"])
async def test_a_level_3_pattern_is_proposed_as_a_rule_and_its_backtest_catches_it(
    tmp_path: Path, code: str
) -> None:
    played = Played(code, 1)
    collected = await collected_from(tmp_path / "learning.db", [played])
    llm = ScriptedLLM(proposing(new_rule(FOR_SCENARIO[code])))

    proposal, _ = await a_round(tmp_path, collected, llm)

    assert proposal.status == "waiting" and proposal.problem is None
    (change,) = proposal.changes
    assert change.kind == "new_rule" and change.status == "waiting"
    assert change.definition is not None
    assert change.definition.typology == LEVELS[code].typology  # the answer, read by the test
    backtest = change.backtest
    assert backtest is not None and backtest.events == len(played.fed)
    caught = {a for e in backtest.examples_gained for a in e.account_ids}
    assert caught and caught <= played.accounts  # it catches the scenario and no bystander
    assert backtest.flagged.not_investigated == backtest.flagged.groups
    assert [s.tool for s in proposal.steps] == [
        "overview", "find_groups", "test_rule", "submit_proposal"
    ]  # fmt: skip


async def test_the_proposer_sees_summaries_never_display_names(tmp_path: Path) -> None:
    played = Played("X2", 0)
    collected = await collected_from(tmp_path / "learning.db", [played])
    llm = ScriptedLLM(proposing(new_rule(STRUCTURING)))

    await a_round(tmp_path, collected, llm)

    text = str([r.history for r in llm.requests])
    names = [a.display_name for a in played.all_accounts()]
    assert not [n for n in names if n in text]
    (groups,) = results(llm.requests[-1], "find_groups")
    top = groups["shown"][0]
    assert set(top["account_ids"]) == played.accounts  # the cash-out bunches up the most
    assert top["events"] >= 3


async def test_the_tools_explain_their_errors(tmp_path: Path) -> None:
    collected = await collected_from(tmp_path / "learning.db", [Played("X2", 0)])
    replies: list[ModelTurn] = [
        call("find_groups", group_by="device", event="withdrawal_requested"),
        call(
            "find_groups",
            group_by="account",
            event="deposit_attempt",
            where=[{"field": "instrument_fp", "op": "==", "value": "card_fp_1"}],
        ),  # fmt: skip
        call("test_rule", definition={**STRUCTURING, "window_s": 0}),
        call("test_threshold", rule_id="R1", setting="r2_window_s", value=30),
        call("test_switch_off", rule_id="R9"),
        call("describe_accounts", account_ids=[]),
        call("submit_proposal", summary="Nothing to change.", changes=[]),
    ]
    llm = ScriptedLLM(replies)

    proposal, _ = await a_round(tmp_path, collected, llm)

    errors = [s.summary for s in proposal.steps if s.error]
    assert len(errors) == 6
    assert "carry no device" in errors[0]
    assert "can be counted (distinct), not tested" in errors[1]
    assert "window_s" in errors[2]
    assert "start with r1_" in errors[3]
    assert "no rule R9" in errors[4]
    assert proposal.status == "decided" and proposal.changes == []


async def test_a_bad_submission_gets_one_more_try_then_is_kept_with_its_problem(
    tmp_path: Path,
) -> None:
    collected = await collected_from(tmp_path / "learning.db", [Played("X2", 0)])
    bad = {**STRUCTURING, "typology": "no_fraud_found"}
    replies = [
        call("submit_proposal", summary="s", changes=[new_rule(bad), new_rule(STRUCTURING)]),
        call("submit_proposal", summary="s", changes=[new_rule(bad), new_rule(STRUCTURING)]),
    ]
    llm = ScriptedLLM(replies)

    proposal, _ = await a_round(tmp_path, collected, llm)

    first = results(llm.requests[1], "submit_proposal")[0]
    assert "fix these and submit again" in first["error"]
    refused, kept = proposal.changes
    assert refused.problem is not None and "no_fraud_found" in refused.problem
    assert refused.status == "rejected" and refused.backtest is None
    assert kept.problem is None and kept.backtest is not None
    assert proposal.status == "waiting"


async def test_threshold_and_switch_off_changes_are_backtested(tmp_path: Path) -> None:
    collected = await collected_from(tmp_path / "learning.db", [Played("F1", 0)])
    changes = [
        {"kind": "threshold", "reasoning": "Too loose.", "rule_id": "R1",
         "setting": "r1_min_withdrawal_share", "value": 1.0},
        {"kind": "switch_off", "reasoning": "Noisy.", "rule_id": "R3"},
    ]  # fmt: skip
    llm = ScriptedLLM([call("submit_proposal", summary="s", changes=changes)])

    proposal, _ = await a_round(tmp_path, collected, llm)

    threshold, off = proposal.changes
    assert threshold.current == 0.5 and threshold.value == 1.0
    assert threshold.backtest is not None and threshold.backtest.lost.groups >= 1
    assert off.backtest is not None and off.backtest.kind == "switch_off"


async def test_a_round_without_a_model_says_why_and_counts_as_a_round(tmp_path: Path) -> None:
    collected = await collected_from(tmp_path / "learning.db", [])

    proposal, proposals = await a_round(tmp_path, collected, None)

    assert proposal.status == "failed"
    assert proposal.problem == "no proposal: no model key is configured"
    schedule = await proposals.schedule(NOW, {})
    assert schedule.last_round_at == NOW


async def test_a_model_that_never_submits_fails_the_round(tmp_path: Path) -> None:
    collected = await collected_from(tmp_path / "learning.db", [])
    llm = ScriptedLLM(lambda request: say("Thinking about it."))

    proposal, _ = await a_round(tmp_path, collected, llm)

    assert proposal.status == "failed"
    assert proposal.problem == "the model did not submit"


async def test_only_one_round_runs_at_a_time(tmp_path: Path) -> None:
    collected = await collected_from(tmp_path / "learning.db", [])
    rules, proposals = await stores(tmp_path / "learning.db")
    async with proposals.lock:
        with pytest.raises(RoundBusy):
            await _round(collected, rules, proposals, None, DetectionConfig())


# --- merging ---


async def test_a_new_round_merges_the_waiting_proposals_and_states_their_conflicts(
    tmp_path: Path,
) -> None:
    collected = await collected_from(tmp_path / "learning.db", [Played("F1", 0)])
    rules, proposals = await stores(tmp_path / "learning.db")
    raise_it = {"kind": "threshold", "reasoning": "Wider.", "rule_id": "R1",
                "setting": "r1_window_s", "value": 120}  # fmt: skip
    lower_it = {**raise_it, "reasoning": "Narrower.", "value": 30}
    first = await _round(
        collected, rules, proposals,
        ScriptedLLM([call("submit_proposal", summary="one", changes=[raise_it])]),
        DetectionConfig(),
    )  # fmt: skip
    assert first.status == "waiting"

    def merging(request: Request) -> ModelTurn:
        if not results(request, "earlier_proposals"):
            assert "1 earlier proposal(s) still wait" in request.history[0].text  # type: ignore[union-attr]
            return call("earlier_proposals")
        earlier = results(request, "earlier_proposals")[0]["proposals"][0]
        carried = f"{earlier['proposal_id']}/{earlier['changes'][0]['change_id']}"
        return call("submit_proposal", summary="two",
                    changes=[{**lower_it, "carries": [carried, "prop_unknown/c9"]}])  # fmt: skip

    second = await _round(collected, rules, proposals, ScriptedLLM(merging), DetectionConfig())

    assert second.merged_from == [first.proposal_id]
    assert second.changes[0].carries == [f"{first.proposal_id}/c1"]
    (conflict,) = second.conflicts
    assert conflict.target == "r1_window_s"
    assert "raises r1_window_s to 120" in conflict.description
    assert "lowers r1_window_s to 30" in conflict.description
    assert conflict.changes == [f"{first.proposal_id}/c1", f"{second.proposal_id}/c1"]
    merged = await proposals.get(first.proposal_id)
    assert merged.status == "merged" and merged.merged_into == second.proposal_id
    assert [c.status for c in merged.changes] == ["merged"]
    assert [p.proposal_id for p in await proposals.waiting()] == [second.proposal_id]


async def test_a_failed_round_leaves_the_waiting_proposals_alone(tmp_path: Path) -> None:
    collected = await collected_from(tmp_path / "learning.db", [Played("X2", 0)])
    rules, proposals = await stores(tmp_path / "learning.db")
    first = await _round(
        collected, rules, proposals,
        ScriptedLLM([call("submit_proposal", summary="s", changes=[new_rule(STRUCTURING)])]),
        DetectionConfig(),
    )  # fmt: skip

    await _round(collected, rules, proposals, None, DetectionConfig())

    assert (await proposals.get(first.proposal_id)).status == "waiting"


def test_conflicts_include_a_rule_both_changed_and_switched_off() -> None:
    def proposal(pid: str, change: dict[str, Any]) -> Proposal:
        return Proposal.model_validate(
            {"proposal_id": pid, "created_at": NOW, "cause": "manual", "status": "waiting",
             "changes": [{"change_id": "c1", **change}]}
        )  # fmt: skip

    off = proposal("p1", {"kind": "switch_off", "rule_id": "R4"})
    tighter = proposal("p2", {"kind": "threshold", "rule_id": "R4", "setting": "r4_window_s",
                              "value": 30, "current": 60})  # fmt: skip
    same = proposal("p3", {"kind": "threshold", "rule_id": "R2", "setting": "r2_window_s",
                           "value": 30, "current": 300})  # fmt: skip
    same_again = proposal("p4", {"kind": "threshold", "rule_id": "R2", "setting": "r2_window_s",
                                 "value": 30, "current": 300})  # fmt: skip

    (conflict,) = find_conflicts([off, tighter, same, same_again])
    assert conflict.target == "rule R4"
    assert "switches R4 off" in conflict.description


# --- the trigger ---


def test_each_trigger_counts_in_its_own_unit() -> None:
    start = {"events": 100, "investigated": 4, "reviewed": 1}
    by_time = Schedule(trigger="time", every=30, since=NOW, totals_since=start)
    assert not by_time.due(NOW + timedelta(days=29), start)
    assert by_time.due(NOW + timedelta(days=30), start)
    assert round_due_in(by_time, NOW + timedelta(days=29), start) == "in 1 day, 0:00:00"

    by_events = Schedule(trigger="events", every=1_000, since=NOW, totals_since=start)
    assert not by_events.due(NOW, {**start, "events": 1_099})
    assert by_events.due(NOW, {**start, "events": 1_100})
    assert round_due_in(by_events, NOW, {**start, "events": 600}) == "after 500 more events"

    by_reviews = Schedule(trigger="reviewed", every=5, since=NOW, totals_since=start)
    assert by_reviews.due(NOW, {**start, "reviewed": 6})
    assert round_due_in(by_reviews, NOW, {**start, "reviewed": 9}) == "due now"


async def test_the_schedule_is_kept_bounded_and_logged(tmp_path: Path) -> None:
    _, proposals = await stores(tmp_path / "learning.db")

    first = await proposals.schedule(NOW, {"events": 7})
    assert first.trigger == "time" and first.every == 30 and first.since == NOW
    with pytest.raises(ValueError, match="from 1000"):
        await proposals.set_schedule("events", 10, now=NOW, totals={})
    changed = await proposals.set_schedule("reviewed", 25, now=NOW, totals={"reviewed": 3})
    assert changed.trigger == "reviewed" and changed.totals_since == {"reviewed": 3}
    assert (await proposals.schedule(NOW, {})).every == 25
