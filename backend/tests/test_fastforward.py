"""Fast-forward (docs/design.md, section 4): weeks of scenarios on a simulated clock, with a
simulated reviewer whose verdicts fill the memory."""

import json
import random
from datetime import timedelta
from pathlib import Path

import pytest

from app.domain.cases import CaseReport
from app.learning.memory import MemoryStore
from app.learning.seed import export_seed, load_seed
from app.scoring.fastforward import FastForwardConfig, fast_forward
from app.scoring.reviewer import SimulatedReviewer
from app.simulator.ground_truth import ScenarioRecord
from app.simulator.scenarios.catalogue import CATALOGUE
from tests.agent_support import T0
from tests.test_memory import record

pytestmark = pytest.mark.anyio

CASH_OUT = {"withdrawal_share": 0.96, "turnover": 0.0, "method_switch": 1.0, "accounts": 1.0}
WINNER = {"withdrawal_share": 0.95, "turnover": 1.4, "method_switch": 0.0, "accounts": 1.0}


def report(typology: str, action: str) -> CaseReport:
    return CaseReport.model_validate(
        {
            "account_ids": ["acc_a"],
            "summary": "Summary.",
            "timeline": [{"time": T0.isoformat(), "description": "x", "event_ids": ["evt_1"]}],
            "findings": [{"claim": "x", "evidence_event_ids": ["evt_1"]}],
            "typology": typology,
            "innocent_explanation": "x",
            "confidence": 0.7,
            "recommended_action": action,
        }
    )


def truth(code: str) -> ScenarioRecord:
    spec = CATALOGUE[code]
    return ScenarioRecord(
        run_id="run_1",
        scenario=code,  # type: ignore[arg-type]
        fraud=spec.fraud,
        typology=spec.typology,
        origin="injected",
        account_ids=["acc_a"],
        event_ids=["evt_1"],
        started_at=T0,
        finished_at=T0 + timedelta(seconds=30),
    )


# The simulated reviewer


def test_the_reviewer_approves_a_right_answer_and_rejects_a_wrong_one() -> None:
    reviewer = SimulatedReviewer(random.Random(1))

    right = reviewer.review(report("low_trade_cashout", "hold_withdrawal"), truth("F1"), CASH_OUT)
    missed = reviewer.review(report("no_fraud_found", "monitor"), truth("F1"), CASH_OUT)
    false_alarm = reviewer.review(report("low_trade_cashout", "escalate"), truth("D1"), WINNER)
    cleared = reviewer.review(report("no_fraud_found", "monitor"), truth("D1"), WINNER)
    background = reviewer.review(report("no_fraud_found", "no_action"), None, WINNER)

    assert [v.decision for v in (right, missed, false_alarm, cleared, background)] == [
        "approve",
        "reject",
        "reject",
        "approve",
        "approve",
    ]


def test_a_cleared_case_is_cleared_with_reassuring_facts_not_suspicious_ones() -> None:
    traveller = {"withdrawal_share": 0.0, "new_country": 1.0, "credentials_changed": 0.0}
    hijacked = {"withdrawal_share": 0.9, "new_country": 1.0, "credentials_changed": 1.0}
    reviewer = SimulatedReviewer(random.Random(1))

    cleared = reviewer.review(report("no_fraud_found", "monitor"), truth("D4"), traveller)
    missed = reviewer.review(report("no_fraud_found", "monitor"), truth("F5"), hijacked)

    assert cleared.decision == "approve"
    assert "nothing about the account was changed after the new country" in cleared.reason
    assert "new country was followed by changed credentials" in missed.reason


def test_the_reviewers_reasons_come_from_the_evidence_not_the_answer_key() -> None:
    reviewer = SimulatedReviewer(random.Random(1))

    false_alarm = reviewer.review(report("low_trade_cashout", "escalate"), truth("D1"), WINNER)
    missed = reviewer.review(report("no_fraud_found", "monitor"), truth("F1"), CASH_OUT)

    assert "went back to the method the money came from" in false_alarm.reason
    assert "different method" in missed.reason
    for verdict in (false_alarm, missed):
        assert not any(code in verdict.reason for code in CATALOGUE)
        assert "scenario" not in verdict.reason.lower()
        assert "ground" not in verdict.reason.lower()


def test_a_careless_reviewer_gets_some_verdicts_wrong() -> None:
    careless = SimulatedReviewer(random.Random(7), error_rate=0.5)
    right = report("low_trade_cashout", "hold_withdrawal")

    decisions = [careless.review(right, truth("F1"), CASH_OUT).decision for _ in range(200)]

    assert 60 < decisions.count("reject") < 140


# The seed file


async def test_a_seed_fills_an_empty_memory_and_never_a_used_one(tmp_path: Path) -> None:
    source = MemoryStore(tmp_path / "source.db")
    await source.create_schema()
    await source.save(record("case_a"))
    await source.review("case_a", "reject", "Salary", reviewer="simulated", at=T0)
    seed = tmp_path / "seed.json"
    await export_seed(source, seed)

    empty = MemoryStore(tmp_path / "empty.db")
    await empty.create_schema()
    used = MemoryStore(tmp_path / "used.db")
    await used.create_schema()
    await used.save(record("case_mine"))

    assert await load_seed(empty, seed) == 1
    assert await load_seed(used, seed) == 0
    assert [(r.case_id, r.decision) for r in await empty.all()] == [("case_a", "reject")]
    assert [r.case_id for r in await used.all()] == ["case_mine"]
    assert json.loads(seed.read_text())["records"][0]["reviewer"] == "simulated"
    for store in (source, empty, used):
        await store.dispose()


async def test_a_missing_seed_file_loads_nothing(tmp_path: Path) -> None:
    memory = MemoryStore(tmp_path / "learning.db")
    await memory.create_schema()

    assert await load_seed(memory, tmp_path / "absent.json") == 0
    await memory.dispose()


# The whole run


async def test_fast_forward_fills_memory_with_reviewed_cases(tmp_path: Path) -> None:
    memory = MemoryStore(tmp_path / "learning.db")
    await memory.create_schema()

    result = await fast_forward(FastForwardConfig(seed=5, days=0.25), memory)

    kept = await memory.all()
    await memory.dispose()
    assert result.scenarios == 24  # six hours at four scenarios an hour
    assert result.simulated_s >= 6 * 3600 * 0.9
    assert len(kept) == result.remembered >= result.scenarios * 0.8
    assert all(r.reviewer == "simulated" and r.decision for r in kept)
    assert result.approved + result.rejected == len(kept)
    # Later investigations found earlier cases in memory.
    assert result.lookups_with_precedents > 0


async def test_an_app_with_an_empty_memory_starts_from_the_seed(tmp_path: Path) -> None:
    from app.runtime import Runtime
    from tests.test_runtime import fast_settings

    source = MemoryStore(tmp_path / "source.db")
    await source.create_schema()
    await source.save(record("case_seeded"))
    await export_seed(source, tmp_path / "seed.json")
    await source.dispose()

    runtime = Runtime(
        fast_settings(tmp_path, memory_seed_path=tmp_path / "seed.json", simulator_enabled=False)
    )
    await runtime.start()
    try:
        assert runtime.memory is not None
        assert [r.case_id for r in await runtime.memory.all()] == ["case_seeded"]
    finally:
        await runtime.stop()
