"""Replay mode (owner's decision, 12 Dec 2026): a recorded scenario is played again exactly
and the investigation recorded with it is replayed onto it, translated to the new IDs, times,
devices, addresses and instruments. Everything here runs offline."""

from datetime import timedelta
from pathlib import Path

import pytest

from app.agent.llm.base import ModelTurn, ToolCall
from app.agent.llm.fake import Request, ScriptedLLM
from app.agent.llm.replay import RecordedInvestigation, ReplayLLM
from app.agent.prompts import SUBMIT
from app.agent.tools import MEMORY_TOOL
from app.scoring.record import RECORDABLE, REPLAY_START, flagged_seed, play, problems, record
from app.simulator.scenarios.levels import SCENARIOS
from app.simulator.scenarios.recorded import RecordedScenario, load
from tests.agent_support import honest

pytestmark = pytest.mark.anyio


def knowing(code: str) -> ScriptedLLM:
    """The honest investigator, but with the scenario's answer (only a test may know it):
    level 2 is graded wrongly on purpose, so the flag's severity would mislead it."""
    spec = SCENARIOS[code]

    def policy(request: Request) -> ModelTurn:
        turn = honest(request)
        (call,) = turn.tool_calls if turn.tool_calls[0].name == SUBMIT else (None,)
        if call is None:
            return turn
        report = dict(call.arguments)
        if spec.fraud:
            report["typology"] = spec.typology
            if report["recommended_action"] == "monitor":
                report["recommended_action"] = "escalate"
        else:
            report["typology"], report["recommended_action"] = "no_fraud_found", "monitor"
        return ModelTurn(tool_calls=[ToolCall(call.call_id, SUBMIT, report)], input_tokens=500)

    return ScriptedLLM(policy)


async def test_a_run_that_misses_the_fraud_is_not_kept(tmp_path: Path) -> None:
    def fooled(request: Request) -> ModelTurn:
        turn = honest(request)
        call = turn.tool_calls[0]
        if call.name != SUBMIT:
            return turn
        report = {**call.arguments, "typology": "no_fraud_found", "recommended_action": "monitor"}
        return ModelTurn(tool_calls=[ToolCall(call.call_id, SUBMIT, report)], input_tokens=500)

    found = await record(
        "F1",
        ScriptedLLM(fooled),
        seed=11,
        scenario_directory=tmp_path / "s",
        agent_directory=tmp_path / "a",
    )

    assert found and "named no_fraud_found, the answer is low_trade_cashout" in found[0]
    assert not (tmp_path / "s").exists()


def test_levels_1_and_2_are_recordable_and_level_3_is_not() -> None:
    assert [code for code in SCENARIOS if not code.startswith("X")] == RECORDABLE


@pytest.mark.parametrize("code", RECORDABLE)
async def test_a_recorded_scenario_and_its_investigations_replay_exactly(
    code: str, tmp_path: Path
) -> None:
    scenarios, agent = tmp_path / "scenarios", tmp_path / "agent"

    found = await record(
        code, knowing(code), seed=11, scenario_directory=scenarios, agent_directory=agent
    )

    assert found == []
    recorded = load(scenarios)[code]
    assert recorded.investigations
    assert sorted(p.name for p in agent.glob("*.json")) == sorted(recorded.investigations)
    for name in recorded.investigations:  # every recording consulted the seed memory
        recording = ReplayLLM.load(agent).find(json_flag(agent / name))
        assert recording is not None
        assert any(c.name == MEMORY_TOOL for i in recording.items for c in i.tool_calls)
    original = await play(code, knowing(code), seed=await flagged_seed(code, 11))
    replayed = await play(
        code, ReplayLLM.load(agent), seed=99, start=REPLAY_START, recording=recorded
    )
    assert problems(replayed) == []
    # The same conclusions, about new accounts and events.
    pairs = list(zip(original.investigations, replayed.investigations, strict=True))
    for before, after in pairs:
        assert before.outcome.report is not None and after.outcome.report is not None
        assert after.outcome.report.typology == before.outcome.report.typology
        assert after.outcome.report.recommended_action == (before.outcome.report.recommended_action)
        cited_after = after.outcome.report.cited_event_ids()
        assert cited_after and cited_after.isdisjoint(before.outcome.report.cited_event_ids())
        assert after.flag.created_at - before.flag.created_at > timedelta(days=3)


async def test_recording_again_replaces_the_old_investigation_files(tmp_path: Path) -> None:
    scenarios, agent = tmp_path / "scenarios", tmp_path / "agent"
    await record(
        "F4", ScriptedLLM(honest), seed=11, scenario_directory=scenarios, agent_directory=agent
    )
    first = set(p.name for p in agent.glob("*.json"))

    await record(
        "F4", ScriptedLLM(honest), seed=12, scenario_directory=scenarios, agent_directory=agent
    )

    assert set(p.name for p in agent.glob("*.json")) == set(load(scenarios)["F4"].investigations)
    assert first.isdisjoint(set(load(scenarios)["F4"].investigations)) or first == set(
        load(scenarios)["F4"].investigations
    )


def json_flag(path: Path) -> dict[str, object]:
    return RecordedInvestigation.model_validate_json(path.read_text()).flag


def committed() -> dict[str, RecordedScenario]:
    return load()


@pytest.mark.parametrize("code", sorted(committed()))
async def test_every_committed_recording_still_replays(code: str) -> None:
    # Fails if a change to the rules, the tools or the validator stops a recording replaying:
    # then it has to be recorded again (`make record`, which costs money).
    recording = committed()[code]

    replayed = await play(code, ReplayLLM.load(), seed=5, start=REPLAY_START, recording=recording)

    assert problems(replayed) == []
    assert len(replayed.investigations) == len(recording.investigations)
    for done in replayed.investigations:
        assert done.outcome.report is not None
        if SCENARIOS[code].fraud:
            assert done.outcome.report.typology == SCENARIOS[code].typology


async def test_recording_stops_asking_the_model_once_the_spending_cap_is_reached() -> None:
    from app.agent.llm.base import LLMError, ModelTurn
    from app.scoring.record import Spend

    # 100,000 input and 10,000 output tokens: $0.15 + $0.075 = $0.225 a turn.
    turn = ModelTurn(text="done", input_tokens=100_000, output_tokens=10_000)
    spend = Spend(ScriptedLLM([turn] * 10), usd_in=1.50, usd_out=7.50, cap_usd=0.50)

    for _ in range(3):  # 0, 0.225 and 0.45 are under the cap, so all three are asked
        await spend.next_turn("system", [], [])

    assert round(spend.usd, 3) == 0.675
    with pytest.raises(LLMError, match=r"spending cap of \$0.50"):
        await spend.next_turn("system", [], [])
