import asyncio
import random
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.bus import InMemoryBus
from app.bus.topics import ACCOUNTS, EVENTS, FLAGS
from app.detection import Detector
from app.detection.worker import DetectionWorker
from app.domain.events import DepositAttempt, Event, Login, new_event
from app.domain.flags import Flag, Severity
from app.domain.ids import IdGenerator
from app.main import create_app
from app.store import Database, FlagStore
from tests.helpers import FakeClock, until
from tests.test_detection_rules import account
from tests.test_runtime import fast_settings

pytestmark = pytest.mark.anyio
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def card_testing(ids: IdGenerator, who: str = "acc_01", start: datetime = T0) -> list[Event]:
    events = [
        new_event(
            ids,
            who,
            start + timedelta(seconds=2 * i),
            DepositAttempt(
                amount=1,
                method="card",
                instrument_fp=f"card_fp_t{i}",
                status="failed",
                failure_reason="issuer_declined",
            ),
        )
        for i in range(4)
    ]
    success = DepositAttempt(
        amount=20, method="card", instrument_fp="card_fp_ok", status="succeeded"
    )
    return [*events, new_event(ids, who, start + timedelta(seconds=10), success)]


def flag(flag_id: str, minute: int, **changes: object) -> Flag:
    values: dict[str, object] = {
        "flag_id": flag_id,
        "rule_id": "R4",
        "account_ids": ["acc_01"],
        "triggering_event_ids": ["evt_1"],
        "severity": Severity.HIGH,
        "reason": "4 deposits failed.",
        "created_at": T0 + timedelta(minutes=minute),
    }
    return Flag(**{**values, **changes})  # type: ignore[arg-type]


@pytest.fixture
async def flags(tmp_path: Path) -> AsyncIterator[FlagStore]:
    db = Database(tmp_path / "flags.db")
    await db.create_schema(fresh=True)
    yield FlagStore(db)
    await db.dispose()


async def test_the_flag_store_keeps_the_latest_state_of_each_flag(flags: FlagStore) -> None:
    await flags.save(flag("flg_1", 0))
    await flags.save(flag("flg_2", 1))
    await flags.save(flag("flg_1", 0, status="superseded"))

    assert [f.flag_id for f in await flags.list()] == ["flg_2", "flg_1"]  # newest first
    assert [f.flag_id for f in await flags.list(status="open")] == ["flg_2"]
    assert (await flags.get("flg_1")).status == "superseded"  # type: ignore[union-attr]
    assert await flags.get("flg_9") is None
    assert len(await flags.list(limit=1)) == 1


async def test_the_worker_publishes_the_flags_the_detector_raises() -> None:
    bus = InMemoryBus()
    clock = FakeClock(T0)
    worker = DetectionWorker(bus, Detector(IdGenerator(clock, random.Random(1)), clock=clock))
    raised = bus.subscribe(FLAGS, name="test")
    tasks = [asyncio.create_task(worker.run_events()), asyncio.create_task(worker.run_accounts())]

    for event in card_testing(IdGenerator(clock, random.Random(2))):
        await bus.publish(EVENTS, event)
    got = await asyncio.wait_for(anext(raised), 2)
    for task in tasks:
        task.cancel()

    assert got.rule_id == "R4"
    assert worker.events_seen == 5


async def test_the_worker_learns_new_accounts_from_the_bus() -> None:
    bus = InMemoryBus()
    clock = FakeClock(T0)
    detector = Detector(IdGenerator(clock, random.Random(1)), clock=clock)
    worker = DetectionWorker(bus, detector)
    task = asyncio.create_task(worker.run_accounts())

    newcomer = account("acc_71", devices=("dev_fp_phone", "dev_fp_laptop"))
    await bus.publish(ACCOUNTS, newcomer)
    await until(lambda: "acc_71" in detector.history.profiles)
    task.cancel()

    assert detector.history.profiles["acc_71"] == newcomer


async def test_a_bad_event_is_logged_and_the_worker_carries_on(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Fussy(Detector):
        def process(self, event: Event) -> list[Flag]:
            if event.account_id == "acc_bad":
                raise RuntimeError("cannot cope")
            return super().process(event)

    bus = InMemoryBus()
    clock = FakeClock(T0)
    worker = DetectionWorker(bus, Fussy(IdGenerator(clock, random.Random(1)), clock=clock))
    raised = bus.subscribe(FLAGS, name="test")
    task = asyncio.create_task(worker.run_events())
    ids = IdGenerator(clock, random.Random(2))

    login = Login(device_fp="dev_fp_x", ip="10.0.0.1", country="GB")
    await bus.publish(EVENTS, new_event(ids, "acc_bad", T0, login))
    for event in card_testing(ids):
        await bus.publish(EVENTS, event)
    got = await asyncio.wait_for(anext(raised), 2)
    task.cancel()

    assert got.rule_id == "R4"
    assert "cannot cope" in caplog.text


def test_the_running_app_stores_flags_and_lists_them(tmp_path: Path) -> None:
    settings = fast_settings(tmp_path, simulator_enabled=False)
    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime  # type: ignore[attr-defined]
        ids = IdGenerator()
        start = datetime.now(UTC)
        for event in card_testing(ids, start=start):
            client.portal.call(runtime.bus.publish, EVENTS, event)  # type: ignore[union-attr]
        deadline = time.monotonic() + 5
        while not (listed := client.get("/api/flags").json()):
            assert time.monotonic() < deadline, "no flag was stored"
            time.sleep(0.02)
        health = client.get("/api/health").json()["world"]

    assert [(f["rule_id"], f["severity"], f["status"]) for f in listed] == [("R4", "high", "open")]
    assert listed[0]["account_ids"] == ["acc_01"]
    assert len(listed[0]["triggering_event_ids"]) == 5
    assert health["flags_open"] == 1
