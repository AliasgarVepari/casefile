"""Memory: past cases kept with their verdicts, and the lookup the investigator must make."""

from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest

from app.agent.llm.fake import ScriptedLLM, call, calls
from app.agent.loop import Investigator
from app.agent.prompts import MEMORY_TOOL, SUBMIT, SYSTEM, SYSTEM_WITH_MEMORY
from app.agent.tools import InvestigationTools, ToolError
from app.bus.memory import InMemoryBus
from app.bus.topics import CASES
from app.domain.cases import CaseFile, CaseReport, Review
from app.domain.flags import Flag, Severity
from app.domain.ids import IdGenerator
from app.learning.features import flag_features
from app.learning.memory import MemoryLookup, MemoryRecord, MemoryStore
from app.learning.similarity import MemoryConfig, closeness, score
from app.learning.writer import MemoryWriter
from app.store import Database
from tests.agent_support import T0, Story, build_story, honest
from tests.helpers import FakeClock, until

pytestmark = pytest.mark.anyio


@pytest.fixture
async def story(tmp_path: Path) -> Story:
    db = Database(tmp_path / "world.db")
    await db.create_schema(fresh=True)
    return await build_story(db, IdGenerator(FakeClock()))


@pytest.fixture
async def memory(tmp_path: Path) -> AsyncIterator[MemoryStore]:
    store = MemoryStore(tmp_path / "learning.db")
    await store.create_schema()
    yield store
    await store.dispose()


def record(case_id: str, rule: str = "R1", **features: float) -> MemoryRecord:
    base = {"withdrawal_share": 0.96, "turnover": 0.0, "method_switch": 1.0, "span_s": 40.0}
    return MemoryRecord(
        case_id=case_id,
        rule_id=rule,  # type: ignore[arg-type]
        severity=Severity.HIGH,
        flag_reason="Deposited, barely traded, withdrew to another method.",
        features={**base, **features},
        typology="low_trade_cashout",
        recommended_action="hold_withdrawal",
        confidence=0.8,
        model="scripted",
        investigated_at=T0,
    )


# Features


async def test_features_are_computed_by_code_from_the_flags_events(story: Story) -> None:
    features = await flag_features(story.flag, story.events, story.accounts)

    assert features["accounts"] == 1
    assert features["withdrawal_share"] == pytest.approx(480 / 500)
    assert features["turnover"] == 0
    assert features["method_switch"] == 1  # card in, e-wallet out
    assert features["span_s"] == 40
    assert features["severity"] == 2
    assert features["account_age_days"] == pytest.approx(30, abs=0.01)


async def test_features_do_not_depend_on_how_late_the_flag_was_raised(story: Story) -> None:
    # A replay must find the same past cases as its recording; processing time varies.
    late = story.flag.model_copy(update={"created_at": story.flag.created_at + timedelta(hours=1)})

    assert await flag_features(late, story.events, story.accounts) == await flag_features(
        story.flag, story.events, story.accounts
    )


# Similarity


def test_closeness_is_one_for_equal_values_and_falls_with_the_gap() -> None:
    assert closeness(5, 5) == 1
    assert closeness(0, 0) == 1
    assert 0 < closeness(80, 100) < 1
    assert closeness(80, 100) > closeness(20, 100)
    assert closeness(0, 100) == 0


def test_a_case_like_this_one_scores_higher_than_one_unlike_it() -> None:
    config = MemoryConfig()
    now = record("now").features
    alike = record("a", withdrawal_share=0.9).features
    unlike = record("b", withdrawal_share=0.1, method_switch=0.0, span_s=900.0).features

    assert score("R1", now, alike, config) > score("R1", now, unlike, config)


# The store


async def test_similar_cases_come_only_from_the_same_rule_best_first(memory: MemoryStore) -> None:
    await memory.save(record("case_far", withdrawal_share=0.2, method_switch=0.0))
    await memory.save(record("case_near", withdrawal_share=0.95))
    await memory.save(record("case_other_rule", rule="R4"))

    found = await memory.similar("R1", record("now").features, MemoryConfig())

    assert [m.record.case_id for m in found.matches] == ["case_near", "case_far"]
    assert found.matches[0].score > found.matches[1].score


async def test_on_equal_scores_a_persons_verdict_comes_before_the_ais(
    memory: MemoryStore,
) -> None:
    await memory.save(record("case_ai_only"))
    await memory.save(record("case_reviewed"))
    await memory.review("case_reviewed", "reject", "Salary withdrawal", reviewer="person", at=T0)

    found = await memory.similar("R1", record("now").features, MemoryConfig())

    assert [m.record.case_id for m in found.matches] == ["case_reviewed", "case_ai_only"]


async def test_the_lookup_counts_decisions_among_the_closest_cases(memory: MemoryStore) -> None:
    for n in range(3):
        await memory.save(record(f"case_{n}"))
    await memory.review("case_0", "reject", "Salary", reviewer="person", at=T0)
    await memory.review("case_1", "approve", None, reviewer="simulated", at=T0)

    found = await memory.similar("R1", record("now").features, MemoryConfig(top_k=2))

    assert len(found.matches) == 2
    assert found.counted == 3
    assert (found.approved, found.rejected, found.undecided) == (1, 1, 1)


async def test_memory_survives_reopening_the_file(tmp_path: Path) -> None:
    first = MemoryStore(tmp_path / "learning.db")
    await first.create_schema()
    await first.save(record("case_kept"))
    await first.dispose()

    again = MemoryStore(tmp_path / "learning.db")
    await again.create_schema()

    assert [r.case_id for r in await again.all()] == ["case_kept"]
    await again.dispose()


# The tool


async def test_the_memory_tool_returns_short_records_and_a_summary_without_world_text(
    story: Story, memory: MemoryStore
) -> None:
    await memory.save(record("case_past"))
    await memory.review(
        "case_past", "reject", "Withdrawal went back to the card", reviewer="person", at=T0
    )
    lookup = MemoryLookup(memory, story.events, story.accounts, _finder(story.flag))
    tools = InvestigationTools(story.events, story.accounts, story.ticks, memory=lookup)

    output = await tools.call(MEMORY_TOOL, {"flag_id": story.flag.flag_id})

    assert output.data["similar_cases"][0]["case_id"] == "case_past"
    assert output.data["similar_cases"][0]["reviewer_decision"] == "reject"
    assert output.data["similar_cases"][0]["reviewer_reason"] == "Withdrawal went back to the card"
    assert output.data["closest_counted"] == 1
    assert "card" not in output.summary  # reviewer text stays out of the trace summary
    assert output.summary == "1 similar past case: 0 approved, 1 rejected, 0 undecided"


async def test_the_memory_tool_refuses_an_unknown_flag(story: Story, memory: MemoryStore) -> None:
    lookup = MemoryLookup(memory, story.events, story.accounts, _finder(story.flag))
    tools = InvestigationTools(story.events, story.accounts, story.ticks, memory=lookup)

    with pytest.raises(Exception, match="flag flg_nope"):
        await tools.call(MEMORY_TOOL, {"flag_id": "flg_nope"})


async def test_without_memory_the_tools_and_prompt_are_unchanged(story: Story) -> None:
    tools = InvestigationTools(story.events, story.accounts, story.ticks)

    assert MEMORY_TOOL not in [spec.name for spec in tools.specs]
    assert MEMORY_TOOL not in SYSTEM
    assert MEMORY_TOOL in SYSTEM_WITH_MEMORY


# The loop


async def test_a_case_file_submitted_before_the_memory_lookup_is_refused_once(
    story: Story, memory: MemoryStore
) -> None:
    investigator = _investigator(
        story,
        memory,
        [
            call(SUBMIT, **story.report()),
            call(MEMORY_TOOL, flag_id=story.flag.flag_id),
            call(SUBMIT, **story.report()),
        ],
    )

    outcome = await investigator.investigate(story.flag)

    assert outcome.status == "awaiting_review"
    refused = [t for t in outcome.trace if t.kind == "validation" and t.error]
    assert refused and MEMORY_TOOL in (refused[0].error or "")


async def test_skipping_the_memory_lookup_twice_leaves_the_case_for_a_person(
    story: Story, memory: MemoryStore
) -> None:
    investigator = _investigator(
        story, memory, [call(SUBMIT, **story.report()), call(SUBMIT, **story.report())]
    )

    outcome = await investigator.investigate(story.flag)

    assert outcome.status == "needs_manual"


async def test_with_memory_the_model_gets_the_memory_prompt_and_tool(
    story: Story, memory: MemoryStore
) -> None:
    seen: list[tuple[str, list[str]]] = []

    def script(request):  # type: ignore[no-untyped-def]
        seen.append((request.system, [t.name for t in request.tools]))
        if len(seen) == 1:
            return calls((MEMORY_TOOL, {"flag_id": story.flag.flag_id}))
        return call(SUBMIT, **story.report())

    lookup = MemoryLookup(memory, story.events, story.accounts, _finder(story.flag))
    tools = InvestigationTools(story.events, story.accounts, story.ticks, memory=lookup)
    outcome = await Investigator(ScriptedLLM(script), tools, story.validator).investigate(
        story.flag
    )

    assert outcome.status == "awaiting_review"
    assert seen[0][0] == SYSTEM_WITH_MEMORY
    assert MEMORY_TOOL in seen[0][1]


async def test_the_flag_under_investigation_is_found_before_the_flag_store_has_it(
    story: Story, memory: MemoryStore
) -> None:
    """The queue and the flag store follow the bus separately, so an investigation can start
    before the store has written its flag. The lookup must not depend on that."""

    async def not_written_yet(flag_id: str) -> Flag | None:
        return None

    lookup = MemoryLookup(memory, story.events, story.accounts, not_written_yet)
    tools = InvestigationTools(story.events, story.accounts, story.ticks, memory=lookup)
    outcome = await Investigator(ScriptedLLM(honest), tools, story.validator).investigate(
        story.flag
    )

    assert outcome.status == "awaiting_review"
    with pytest.raises(ToolError, match="does not exist"):
        await tools.call(MEMORY_TOOL, {"flag_id": "flg_other"}, flag=story.flag)


# The writer


async def test_finished_cases_are_remembered_and_reviews_update_them(
    story: Story, memory: MemoryStore
) -> None:
    bus = InMemoryBus()
    writer = MemoryWriter(bus, memory, story.events, story.accounts)
    task = writer.start()
    report = CaseReport.model_validate(story.report())
    case = CaseFile(
        case_id="case_1",
        flag=story.flag,
        status="investigating",
        created_at=T0,
        updated_at=T0,
    )

    await bus.publish(CASES, case)  # not finished yet: nothing to remember
    finished = case.model_copy(
        update={
            "status": "awaiting_review",
            "report": report,
            "model": "scripted",
            "finished_at": T0 + timedelta(seconds=5),
        }
    )
    await bus.publish(CASES, finished)
    reviewed = finished.model_copy(
        update={
            "status": "approved",
            "review": Review(decision="approve", reason="Clear cash-out", reviewed_at=T0),
        }
    )
    await bus.publish(CASES, reviewed)
    await until(lambda: writer.handled == 3)
    task.cancel()

    [kept] = await memory.all()
    assert kept.case_id == "case_1"
    assert kept.typology == "low_trade_cashout"
    assert kept.features["method_switch"] == 1
    assert (kept.decision, kept.reason, kept.reviewer) == ("approve", "Clear cash-out", "person")


def _finder(flag: Flag):  # type: ignore[no-untyped-def]
    async def find(flag_id: str) -> Flag | None:
        return flag if flag_id == flag.flag_id else None

    return find


def _investigator(story: Story, memory: MemoryStore, turns: list) -> Investigator:  # type: ignore[type-arg]
    lookup = MemoryLookup(memory, story.events, story.accounts, _finder(story.flag))
    tools = InvestigationTools(story.events, story.accounts, story.ticks, memory=lookup)
    return Investigator(ScriptedLLM(turns), tools, story.validator)
