"""Replay mode (owner's decision, 12 Dec 2026): a recorded scenario is played again exactly
and the investigation recorded with it is replayed onto it, translated to the new IDs, times,
devices, addresses and instruments. Everything here runs offline."""

from datetime import timedelta
from pathlib import Path

import pytest

from app.agent.llm.fake import ScriptedLLM
from app.agent.llm.replay import ReplayLLM
from app.scoring.record import REPLAY_START, flagged_seed, play, problems, record
from app.simulator.scenarios.catalogue import CATALOGUE
from app.simulator.scenarios.recorded import RecordedScenario, load
from tests.agent_support import honest

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("code", list(CATALOGUE))
async def test_a_recorded_scenario_and_its_investigations_replay_exactly(
    code: str, tmp_path: Path
) -> None:
    scenarios, agent = tmp_path / "scenarios", tmp_path / "agent"

    found = await record(
        code, ScriptedLLM(honest), seed=11, scenario_directory=scenarios, agent_directory=agent
    )

    assert found == []
    recorded = load(scenarios)[code]
    assert recorded.investigations
    assert sorted(p.name for p in agent.glob("*.json")) == sorted(recorded.investigations)
    original = await play(code, ScriptedLLM(honest), seed=await flagged_seed(code, 11))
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
        if CATALOGUE[code].fraud:
            assert done.outcome.report.typology == CATALOGUE[code].typology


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
