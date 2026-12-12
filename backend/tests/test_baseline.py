"""The evaluation's no-model baseline: what the rules alone would conclude."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.agent.loop import Investigator
from app.domain.flags import Severity
from app.domain.ids import IdGenerator
from app.scoring.baseline import RuleBaseline
from app.store import Database
from tests.agent_support import build_story

pytestmark = pytest.mark.anyio


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(tmp_path / "test.db")
    await database.create_schema()
    yield database
    await database.dispose()


@pytest.mark.parametrize(
    ("severity", "typology", "action"),
    [
        (Severity.HIGH, "low_trade_cashout", "escalate"),
        (Severity.MEDIUM, "low_trade_cashout", "request_documents"),
        (Severity.LOW, "no_fraud_found", "monitor"),
    ],
)
async def test_the_baseline_restates_the_rule_as_a_valid_case_file(
    db: Database, severity: Severity, typology: str, action: str
) -> None:
    story = await build_story(db, IdGenerator())
    flag = story.flag.model_copy(update={"severity": severity})
    llm = RuleBaseline()

    outcome = await Investigator(llm, story.tools, story.validator).investigate(flag)

    assert outcome.status == "awaiting_review", outcome.errors
    assert outcome.report is not None
    assert outcome.report.typology == typology
    assert outcome.report.recommended_action == action
    assert outcome.report.account_ids == flag.account_ids
    assert outcome.report.cited_event_ids() == set(flag.triggering_event_ids)
    assert [entry.kind for entry in outcome.trace] == ["model", "validation"]
    assert (llm.mode, llm.model) == ("scripted", "rules-baseline")
