"""Who investigates: a replay when a recording fits, otherwise the live model within the day's
budget and while the provider is not refusing (owner's decisions, 12 Dec 2026)."""

from typing import Any

from app.agent.llm.fake import ScriptedLLM
from app.agent.llm.replay import RecordedInvestigation, ReplayLLM
from app.agent.loop import Investigator
from app.agent.prompts import flag_facts
from app.cases.agents import Agents, DailyBudget
from app.domain.flags import Flag, Severity
from tests.helpers import FakeClock

T = FakeClock().now


def flag(severity: Severity = Severity.HIGH, reason: str = "Something odd.") -> Flag:
    return Flag(
        flag_id="flg_1",
        rule_id="R1",
        account_ids=["acc_000001"],
        triggering_event_ids=["evt_1"],
        severity=severity,
        reason=reason,
        created_at=T,
    )


class _NoTools:
    specs: list[Any] = []


def investigator(llm: Any) -> Investigator:
    return Investigator(llm, _NoTools(), None)  # type: ignore[arg-type]


def replaying(*flags: Flag) -> Investigator:
    recordings = [
        RecordedInvestigation(model="m", recorded_at=T, flag=flag_facts(f), items=[]) for f in flags
    ]
    return investigator(ReplayLLM(recordings))


def test_the_budget_counts_live_investigations_per_utc_day() -> None:
    clock = FakeClock()
    budget = DailyBudget(2, clock=clock)

    assert (budget.take(), budget.take(), budget.take()) == (True, True, False)
    assert budget.remaining() == 0
    clock.advance(24 * 3600)
    assert budget.remaining() == 2


def test_a_recorded_flag_is_replayed_and_costs_no_budget() -> None:
    recorded = flag(reason="A recorded pattern.")
    budget = DailyBudget(5)
    agents = Agents(investigator(ScriptedLLM([])), replaying(recorded), budget)

    assert agents.choose(recorded) is agents.replay
    assert budget.remaining() == 5
    assert agents.choose(flag()) is agents.live
    assert budget.remaining() == 4


def test_without_budget_only_recorded_flags_are_investigated() -> None:
    recorded = flag(reason="A recorded pattern.")
    agents = Agents(investigator(ScriptedLLM([])), replaying(recorded), DailyBudget(0))

    assert agents.choose(flag()) is None
    assert agents.choose(recorded) is agents.replay
    assert agents.mode == "recorded"
    assert agents.why_not_live() == "today's budget of live investigations is spent"
    assert agents.can_investigate(recorded) and not agents.can_investigate(flag())


def test_a_refusal_pauses_live_investigations_for_a_while() -> None:
    clock = FakeClock()
    agents = Agents(
        investigator(ScriptedLLM([])), replaying(), DailyBudget(5), pause_s=600, clock=clock
    )

    agents.pause()

    assert agents.mode == "recorded"
    assert "refused" in (agents.why_not_live() or "")
    clock.advance(601)
    assert agents.live_ready() and agents.mode == "scripted"


def test_low_flags_are_investigated_live_only_while_budget_is_spare() -> None:
    budget = DailyBudget(4)
    agents = Agents(investigator(ScriptedLLM([])), None, budget, spare_share=0.5)
    low = flag(Severity.LOW)

    assert agents.automatic(low) and agents.automatic(flag(Severity.MEDIUM))
    budget.take()
    budget.take()
    assert not agents.automatic(low)
    assert agents.automatic(flag(Severity.HIGH))


def test_with_no_key_and_no_recordings_nobody_investigates() -> None:
    agents = Agents(None, None, DailyBudget(5))

    assert agents.mode == "off" and not agents.any
    assert agents.why_not_live() == "no model key is configured"
    assert agents.choose(flag()) is None


def test_with_no_key_recorded_flags_are_still_investigated() -> None:
    recorded = flag(Severity.LOW, reason="A recorded look-alike.")
    agents = Agents(None, replaying(recorded), DailyBudget(5))

    assert agents.mode == "recorded"
    assert agents.automatic(recorded)
    assert not agents.automatic(flag())
