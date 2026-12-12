from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import inspect

from app.simulator.ground_truth import GroundTruthStore, ScenarioRecord
from app.store import Database

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def record(run_id: str = "scn_01", **changes: object) -> ScenarioRecord:
    values: dict[str, object] = {
        "run_id": run_id,
        "scenario": "F1",
        "fraud": True,
        "typology": "low_trade_cashout",
        "origin": "injected",
        "account_ids": ["acc_000201"],
        "event_ids": [],
        "started_at": T0,
        "finished_at": None,
    }
    return ScenarioRecord(**{**values, **changes})  # type: ignore[arg-type]


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(tmp_path / "world.db")
    await database.create_schema(fresh=True)
    yield database
    await database.dispose()


@pytest.fixture
async def store(db: Database) -> GroundTruthStore:
    ground_truth = GroundTruthStore(db)
    await ground_truth.create_schema(fresh=True)
    return ground_truth


async def test_a_scenario_is_recorded_when_it_starts_and_completed_when_it_ends(
    store: GroundTruthStore,
) -> None:
    await store.save(record())
    finished = record(event_ids=["evt_1", "evt_2"], finished_at=T0 + timedelta(seconds=30))
    await store.save(finished)

    assert await store.all() == [finished]
    assert await store.get("scn_01") == finished
    assert await store.get("scn_unknown") is None


async def test_records_come_back_oldest_first(store: GroundTruthStore) -> None:
    later = record("scn_02", started_at=T0 + timedelta(seconds=5), scenario="D1", fraud=False)
    await store.save(later)
    await store.save(record("scn_01"))

    assert [r.run_id for r in await store.all()] == ["scn_01", "scn_02"]
    assert await store.count() == 2


async def test_the_shared_schema_knows_nothing_about_ground_truth(tmp_path: Path) -> None:
    # The table is created by the simulator's own store, never by the schema every other
    # package uses, so nothing outside the simulator can reach it by accident.
    database = Database(tmp_path / "plain.db")
    await database.create_schema(fresh=True)
    async with database.engine.connect() as connection:
        tables = await connection.run_sync(lambda c: inspect(c).get_table_names())
    await database.dispose()

    assert "ground_truth" not in tables
    assert {"events", "accounts", "ticks"} <= set(tables)


async def test_a_fresh_start_wipes_earlier_ground_truth(db: Database) -> None:
    first = GroundTruthStore(db)
    await first.create_schema(fresh=True)
    await first.save(record())

    second = GroundTruthStore(db)
    await second.create_schema(fresh=True)

    assert await second.count() == 0


def test_a_record_rejects_an_unknown_scenario() -> None:
    with pytest.raises(ValueError):
        record(scenario="F9")
