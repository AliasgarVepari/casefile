from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest

from app.domain.cases import CaseFile, CaseReport, TraceEntry
from app.domain.flags import Flag, Severity
from app.store import CaseStore, Database
from tests.agent_support import T0

pytestmark = pytest.mark.anyio


@pytest.fixture
async def store(tmp_path: Path) -> AsyncIterator[CaseStore]:
    db = Database(tmp_path / "cases.db")
    await db.create_schema()
    yield CaseStore(db)
    await db.dispose()


def case(number: int, status: str = "queued", **changes: object) -> CaseFile:
    flag = Flag(
        flag_id=f"flg_{number}",
        rule_id="R4",
        account_ids=["acc_a"],
        triggering_event_ids=["evt_1"],
        severity=Severity.MEDIUM,
        reason="3 deposits failed within 60s using 2 different instruments, then one succeeded.",
        created_at=T0 + timedelta(seconds=number),
    )
    values: dict[str, object] = {
        "case_id": f"case_{number}",
        "flag": flag,
        "status": status,
        "created_at": flag.created_at,
        "updated_at": flag.created_at,
    }
    values.update(changes)
    return CaseFile.model_validate(values)


async def test_a_case_is_saved_and_read_back_whole(store: CaseStore) -> None:
    report = CaseReport(
        account_ids=["acc_a"],
        summary="Several cards failed, then one worked.",
        timeline=[{"time": T0, "description": "Failed deposit", "event_ids": ["evt_1"]}],
        findings=[{"claim": "Card testing pattern.", "evidence_event_ids": ["evt_1"]}],
        typology="card_testing",
        innocent_explanation="A customer with an expired card; ruled out by three cards.",
        confidence=0.7,
        recommended_action="restrict_account",
    )
    saved = case(
        1,
        "awaiting_review",
        mode="scripted",
        model="scripted-model",
        report=report,
        trace=[TraceEntry(kind="tool", name="get_transactions", duration_ms=3)],
    )

    await store.save(saved)

    assert await store.get("case_1") == saved
    assert await store.for_flag("flg_1") == saved
    assert await store.get("case_404") is None


async def test_saving_again_replaces_the_case(store: CaseStore) -> None:
    await store.save(case(1))
    await store.save(case(1, "investigating"))

    stored = await store.get("case_1")
    assert stored is not None
    assert stored.status == "investigating"
    assert await store.count() == 1


async def test_cases_are_listed_newest_first_and_filtered_by_status(store: CaseStore) -> None:
    for number, status in [(1, "queued"), (2, "awaiting_review"), (3, "queued")]:
        await store.save(case(number, status))

    assert [c.case_id for c in await store.list()] == ["case_3", "case_2", "case_1"]
    assert [c.case_id for c in await store.list(status="queued")] == ["case_3", "case_1"]
    assert [c.case_id for c in await store.list(limit=1)] == ["case_3"]
    assert await store.count(status="queued") == 2
