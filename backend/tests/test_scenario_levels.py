"""Levels in the live world (docs/design.md, section 5): the run starts at level 1 and moves up
after a number of scenarios; injection and the random mix offer the current level and below."""

from pathlib import Path
from typing import get_args

import pytest
from fastapi.testclient import TestClient

from app.domain.cases import Typology
from app.main import create_app
from app.scoring.reviewer import PATTERN
from app.simulator.ground_truth import GroundTruthStore, ScenarioTypology
from app.simulator.scenarios import SCENARIOS, ScenarioConfig, ScenarioUnavailable
from app.store import Database
from tests.helpers import FakeClock
from tests.test_api_cases import runtime_of, wait_for
from tests.test_runtime import fast_settings
from tests.test_scenarios import Stage

pytestmark = pytest.mark.anyio


def level_stage(clock: FakeClock, **config: object) -> Stage:
    settings = {"random_per_hour": 0, "max_active": 99, **config}
    return Stage(clock, config=ScenarioConfig(**settings))  # type: ignore[arg-type]


def test_every_scenario_has_a_level_and_the_three_levels_are_all_there() -> None:
    by_level = {level: [c for c, s in SCENARIOS.items() if s.level == level] for level in (1, 2, 3)}

    assert by_level[1] == ["F1", "F2", "F3", "F4", "F5", "D1", "D2", "D3", "D4"]
    assert by_level[2] == [f"H{n}" for n in range(1, 9)]
    assert by_level[3] == [f"X{n}" for n in range(1, 6)]


def test_a_scenario_above_the_current_level_is_refused_with_its_level(clock: FakeClock) -> None:
    stage = level_stage(clock)

    assert stage.director.level == 1
    with pytest.raises(ScenarioUnavailable, match="level 2"):
        stage.director.start("H1", clock())
    with pytest.raises(ScenarioUnavailable, match="level 3"):
        stage.director.start("X1", clock())


def test_the_level_goes_up_after_enough_scenarios_and_stops_at_the_top(clock: FakeClock) -> None:
    stage = level_stage(clock, level_after=3)
    director = stage.director

    for code in ("F1", "D1"):
        director.start(code, clock())
    assert (director.level, director.next_level_in) == (1, 1)
    director.start("F2", clock())
    assert director.level == 2
    director.start("H1", clock())  # unlocked now

    for code in ("H2", "D2"):
        director.start(code, clock())
    assert director.level == 3
    director.start("X1", clock())
    for code in ("X2", "X3", "F3"):
        director.start(code, clock())
    assert (director.level, director.next_level_in) == (3, None)


def test_a_refused_scenario_does_not_count_toward_the_next_level(clock: FakeClock) -> None:
    stage = level_stage(clock, level_after=2)
    stage.director.start("F1", clock())
    with pytest.raises(ScenarioUnavailable):
        stage.director.start("H1", clock())

    assert (stage.director.level, stage.director.next_level_in) == (1, 1)


def test_level_after_zero_never_moves_up_and_a_start_level_can_be_set(clock: FakeClock) -> None:
    still = level_stage(clock, level_after=0)
    for code in ("F1", "F2", "F3"):
        still.director.start(code, clock())
    assert (still.director.level, still.director.next_level_in) == (1, None)

    started = level_stage(clock, start_level=3)
    started.director.start("X4", clock())
    assert started.director.level == 3


def test_the_random_mix_offers_the_current_level_and_below(clock: FakeClock) -> None:
    def levels_offered(level: int) -> set[int]:
        director = level_stage(clock, start_level=level, level_after=0).director
        return {SCENARIOS[code].level for code in director.offered()}

    assert levels_offered(1) == {1}
    assert levels_offered(2) == {1, 2}
    assert levels_offered(3) == {1, 2, 3}

    stage = level_stage(clock, random_per_hour=3600, start_level=3, level_after=0)
    started = []
    for _ in range(200):
        stage.move_prices()
        clock.advance(0.5)
        started += stage.director.step(clock()).started
    assert started and all(s.spec.code in stage.director.offered() for s in started)


async def test_the_answer_key_records_level_2_and_3_runs(clock: FakeClock, tmp_path: Path) -> None:
    db = Database(tmp_path / "world.db")
    store = GroundTruthStore(db)
    await store.create_schema(fresh=True)
    stage = level_stage(clock, start_level=3)
    try:
        for code in ("H4", "X2"):
            script, _ = stage.play(code)
            await store.save(script.record(finished_at=clock()))
        records = {r.scenario: r for r in await store.all()}
    finally:
        await db.dispose()

    assert (records["H4"].level, records["H4"].fraud, records["H4"].typology) == (
        2,
        False,
        "no_fraud_found",
    )
    assert (records["X2"].level, records["X2"].fraud, records["X2"].typology) == (
        3,
        True,
        "structuring",
    )


def test_the_case_file_names_every_answer_and_the_reviewer_knows_all() -> None:
    """Level 3's typologies joined the case file with rule proposals (M14)."""
    case_file, answer_key = set(get_args(Typology)), set(get_args(ScenarioTypology))

    assert case_file == answer_key
    assert {s.typology for s in SCENARIOS.values()} <= answer_key
    assert answer_key - {"no_fraud_found"} <= set(PATTERN)


def test_the_api_lists_every_level_and_refuses_one_not_reached(tmp_path: Path) -> None:
    settings = fast_settings(tmp_path, inject_interval_per_ip_s=0, scenario_level_after=0)
    with TestClient(create_app(settings)) as c:
        listed = {s["id"]: s for s in c.get("/api/scenarios").json()}
        wait_for(lambda: runtime_of(c).status().price_source is not None)
        refused = c.post("/api/scenarios/H1/inject")
        status = runtime_of(c).status()

    assert len(listed) == len(SCENARIOS)
    assert (listed["F1"]["level"], listed["H1"]["level"], listed["X1"]["level"]) == (1, 2, 3)
    assert listed["H1"]["kind"] == "look_alike" and listed["H5"]["kind"] == "fraud"
    assert refused.status_code == 409 and "level 2" in refused.json()["detail"]
    assert (status.scenario_level, status.scenario_levels, status.next_level_in) == (1, 3, None)


def test_with_a_start_level_the_api_injects_a_harder_scenario(tmp_path: Path) -> None:
    settings = fast_settings(tmp_path, inject_interval_per_ip_s=0, scenario_start_level=2)
    with TestClient(create_app(settings)) as c:
        wait_for(lambda: runtime_of(c).status().price_source is not None)
        response = c.post("/api/scenarios/H3/inject")
        status = runtime_of(c).status()

    assert response.status_code == 202, response.text
    assert response.json()["scenario"] == "H3"
    assert status.scenario_level == 2 and status.next_level_in == 19
