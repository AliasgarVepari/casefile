"""Collected data and backtests (docs/design.md, section 7): replay what was collected through
the detector as it is and as a change would make it, and count what changes. The tests may
read the answers to check the counts; the backtest never does."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.detection.config import DetectionConfig
from app.domain.cases import CaseFile, CaseReport, Review
from app.domain.flags import Flag, Severity
from app.learning.backtest import NEW_RULE_ID, Backtester, Setup
from app.learning.collected import CollectedData
from app.learning.db import learning_engine
from tests.collected_support import Played, collected_from
from tests.rule_examples import HEDGING_RING, STRUCTURING, active, definition

pytestmark = pytest.mark.anyio


@pytest.fixture(scope="module")
def x2() -> Played:
    return Played("X2", 0)


async def test_collected_data_keeps_events_accounts_and_totals(tmp_path: Path, x2: Played) -> None:
    collected = await collected_from(tmp_path / "learning.db", [x2])

    snapshot = await collected.snapshot()
    assert len(snapshot.events) == len(x2.fed)
    assert [e.occurred_at for e in snapshot.events] == sorted(e.occurred_at for e in x2.fed)
    assert {a.account_id for a in snapshot.accounts} >= x2.accounts
    assert (await collected.totals())["events"] == len(x2.fed)
    again = await collected.add_events(x2.fed[:10])
    assert again == 0  # an event is collected once
    assert (await collected.totals())["events"] == len(x2.fed)


async def test_the_oldest_events_go_beyond_the_cap_and_the_total_keeps_counting(
    tmp_path: Path, x2: Played
) -> None:
    collected = await collected_from(tmp_path / "learning.db", [x2], max_events=500)
    await collected.prune()

    snapshot = await collected.snapshot()
    assert len(snapshot.events) == 500
    newest = sorted(x2.fed, key=lambda e: e.event_id)[-500:]
    assert {e.event_id for e in snapshot.events} == {e.event_id for e in newest}
    assert (await collected.totals())["events"] == len(x2.fed)


def _case(flag: Flag, *, fraud: bool, decision: str | None, at_offset_s: float = 5) -> CaseFile:
    at = flag.created_at + timedelta(seconds=at_offset_s)
    report = CaseReport.model_validate(
        {
            "account_ids": flag.account_ids,
            "summary": "s",
            "timeline": [{"time": at.isoformat(), "description": "d", "event_ids": ["evt_1"]}],
            "findings": [{"claim": "c", "evidence_event_ids": ["evt_1"]}],
            "typology": "structuring" if fraud else "no_fraud_found",
            "innocent_explanation": "e",
            "confidence": 0.8,
            "recommended_action": "hold_withdrawal" if fraud else "no_action",
        }
    )
    review = (
        None if decision is None else Review(decision=decision, reason="checked", reviewed_at=at)  # type: ignore[arg-type]
    )
    return CaseFile(
        case_id=f"case_{flag.flag_id}",
        flag=flag,
        status="approved" if decision == "approve" else "awaiting_review",
        created_at=flag.created_at,
        updated_at=at,
        report=report,
        review=review,
    )


async def test_cases_count_once_as_investigated_and_once_as_reviewed(tmp_path: Path) -> None:
    collected = CollectedData(learning_engine(tmp_path / "learning.db"))
    await collected.create_schema()
    flag = Flag(
        flag_id="flg_1",
        rule_id="R1",
        account_ids=["acc_a"],
        triggering_event_ids=["evt_1"],
        severity=Severity.HIGH,
        reason="r",
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    await collected.add_case(_case(flag, fraud=True, decision=None))
    await collected.add_case(_case(flag, fraud=True, decision=None))
    assert await collected.totals() == {"events": 0, "investigated": 1, "reviewed": 0}
    await collected.add_case(_case(flag, fraud=True, decision="reject"))
    await collected.add_case(_case(flag, fraud=True, decision="reject"))
    assert await collected.totals() == {"events": 0, "investigated": 1, "reviewed": 1}
    (outcome,) = (await collected.snapshot()).cases
    assert outcome.ai_fraud is True and outcome.person_fraud is False


async def test_a_new_rule_is_backtested_and_its_matches_are_the_scenarios(
    tmp_path: Path, x2: Played
) -> None:
    collected = await collected_from(tmp_path / "learning.db", [x2])

    result = await Backtester(collected).new_rule(definition(STRUCTURING), Setup(DetectionConfig()))

    assert result.kind == "new_rule" and result.rule_id == NEW_RULE_ID
    assert result.events == len(x2.fed)
    assert result.flagged.groups == 1 and result.flagged.high == 1
    assert result.flagged.not_investigated == 1
    assert result.gained == result.flagged
    assert result.lost.groups == 0
    (example,) = result.examples_gained
    assert set(example.account_ids) == x2.accounts  # the answer, read only by the test
    assert example.reason.startswith("Structured cash-out.")


async def test_what_reviewers_decided_is_split_from_what_the_ai_alone_decided(
    tmp_path: Path, x2: Played
) -> None:
    collected = await collected_from(tmp_path / "learning.db", [x2])
    backtester = Backtester(collected)  # one, so its cached copy must notice each new case
    plain = await backtester.new_rule(definition(STRUCTURING), Setup(DetectionConfig()))
    (example,) = plain.examples_gained
    flag = Flag(
        flag_id="flg_x2",
        rule_id="R1",
        account_ids=example.account_ids,
        triggering_event_ids=["evt_1"],
        severity=Severity.LOW,
        reason="r",
        created_at=example.at,
    )
    await collected.add_case(_case(flag, fraud=True, decision=None))
    by_ai = await backtester.new_rule(definition(STRUCTURING), Setup(DetectionConfig()))
    assert by_ai.flagged.ai_fraud == 1 and by_ai.flagged.not_investigated == 0

    await collected.add_case(_case(flag, fraud=False, decision="reject"))
    by_person = await backtester.new_rule(definition(STRUCTURING), Setup(DetectionConfig()))
    assert by_person.flagged.person_fraud == 1 and by_person.flagged.ai_fraud == 0


async def test_a_loose_rule_shows_its_false_alarms(tmp_path: Path) -> None:
    played = Played("X1", 0)
    collected = await collected_from(tmp_path / "learning.db", [played])

    result = await Backtester(collected).new_rule(
        definition(HEDGING_RING), Setup(DetectionConfig())
    )

    outside = [e for e in result.examples_gained if set(e.account_ids) - played.accounts]
    assert outside
    assert result.flagged.accounts > len(played.accounts)


async def test_a_threshold_change_counts_flags_gained_and_lost(tmp_path: Path) -> None:
    f1 = Played("F1", 0)
    collected = await collected_from(tmp_path / "learning.db", [f1])
    backtester = Backtester(collected)

    stricter = await backtester.threshold(
        "R1", {"r1_min_withdrawal_share": 1.0}, Setup(DetectionConfig())
    )
    assert stricter.lost.groups >= 1 and stricter.gained.groups == 0
    looser = await backtester.threshold("R1", {"r1_window_s": 600}, Setup(DetectionConfig()))
    assert looser.lost.groups == 0


async def test_switching_a_rule_off_loses_every_flag_it_raised(tmp_path: Path) -> None:
    f1 = Played("F1", 0)
    collected = await collected_from(tmp_path / "learning.db", [f1])

    result = await Backtester(collected).switch_off("R1", Setup(DetectionConfig()))

    assert result.kind == "switch_off"
    assert result.flagged.groups == 0
    assert result.lost.groups >= 1
    assert any(set(e.account_ids) & f1.accounts for e in result.examples_lost)


async def test_editing_a_data_rule_compares_it_with_its_current_version(
    tmp_path: Path, x2: Played
) -> None:
    collected = await collected_from(tmp_path / "learning.db", [x2])
    now = Setup(DetectionConfig(), data_rules=(active(STRUCTURING, "N1", "dry_run"),))
    stricter = dict(STRUCTURING, window_s=5)

    result = await Backtester(collected).edit_rule("N1", definition(stricter), now)

    assert result.kind == "edit_rule" and result.rule_id == "N1"
    assert result.lost.groups == 1 and result.flagged.groups == 0


async def test_an_empty_collection_says_so(tmp_path: Path) -> None:
    collected = CollectedData(learning_engine(tmp_path / "learning.db"))
    await collected.create_schema()

    result = await Backtester(collected).new_rule(definition(STRUCTURING), Setup(DetectionConfig()))

    assert result.events == 0 and result.flagged.groups == 0
    assert "No collected data yet" in result.note
