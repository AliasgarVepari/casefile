"""Replay mode in the running app (brief, acceptance criterion 1: with no API key the app runs
in replay mode). Recordings are made here with the scripted investigator, offline."""

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agent.llm.fake import ScriptedLLM
from app.main import create_app
from app.scoring.record import record
from tests.agent_support import honest
from tests.test_api_cases import case_for, inject, runtime_of, wait_for
from tests.test_runtime import fast_settings


@pytest.fixture(scope="module")
def recordings(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    root = tmp_path_factory.mktemp("recordings")
    scenarios, agent = root / "scenarios", root / "agent"
    for code in ("F1", "D4"):
        found = asyncio.run(
            record(
                code,
                ScriptedLLM(honest),
                seed=3,
                scenario_directory=scenarios,
                agent_directory=agent,
            )
        )
        assert found == []
    return scenarios, agent


def app(tmp_path: Path, recordings: tuple[Path, Path], **overrides: Any) -> TestClient:
    scenarios, agent = recordings
    settings = fast_settings(
        tmp_path,
        replay_enabled=True,
        recorded_scenarios_dir=scenarios,
        recorded_investigations_dir=agent,
        inject_interval_per_ip_s=0,
        **overrides,
    )
    llm = overrides.pop("llm", None)
    return TestClient(create_app(settings, llm=llm))


def test_with_no_key_scenarios_and_investigations_come_from_recordings(
    tmp_path: Path, recordings: tuple[Path, Path]
) -> None:
    with app(tmp_path, recordings) as c:
        status = c.get("/api/health").json()["world"]
        fraud = inject(c, "F1")
        look_alike = inject(c, "D4")
        fraud_case = wait_for(lambda: case_for(c, fraud, "awaiting_review"), seconds=60)
        # A recording fits the look-alike's low flag, so it is investigated without asking.
        cleared = wait_for(lambda: case_for(c, look_alike, "awaiting_review"), seconds=60)

    assert status["agent"] == "recorded"
    assert status["agent_note"] == "no model key is configured"
    assert fraud_case["mode"] == "recorded"
    assert fraud_case["report"]["typology"] == "low_trade_cashout"
    assert cleared["mode"] == "recorded"
    assert cleared["flag"]["severity"] == "low"
    assert cleared["report"]["recommended_action"] == "monitor"


def test_with_the_live_model_available_scenarios_are_generated_not_replayed(
    tmp_path: Path, recordings: tuple[Path, Path]
) -> None:
    with TestClient(
        create_app(
            fast_settings(
                tmp_path,
                replay_enabled=True,
                recorded_scenarios_dir=recordings[0],
                recorded_investigations_dir=recordings[1],
            ),
            llm=ScriptedLLM(honest),
        )
    ) as c:
        status = c.get("/api/health").json()["world"]
        inject(c, "F1")
        script = runtime_of(c).director.active[-1]

    assert status["agent"] == "scripted"
    assert script.recording is None


def test_once_the_budget_is_spent_scenarios_are_recordings_again(
    tmp_path: Path, recordings: tuple[Path, Path]
) -> None:
    with TestClient(
        create_app(
            fast_settings(
                tmp_path,
                replay_enabled=True,
                recorded_scenarios_dir=recordings[0],
                recorded_investigations_dir=recordings[1],
                daily_investigation_budget=0,
            ),
            llm=ScriptedLLM(honest),
        )
    ) as c:
        status = c.get("/api/health").json()["world"]
        inject(c, "F1")
        script = runtime_of(c).director.active[-1]

    assert status["agent"] == "recorded"
    assert status["agent_note"] == "today's budget of live investigations is spent"
    assert status["live_budget_left"] == 0
    assert script.recording is not None
