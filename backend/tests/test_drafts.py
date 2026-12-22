"""Lesson drafts (docs/design.md, section 6): what the drafter is shown, and what code refuses."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.agent.llm.base import LLMClient, LLMError, ToolResult
from app.agent.llm.fake import Request, ScriptedLLM, call, say
from app.bus.memory import InMemoryBus
from app.domain.cases import CaseFile, CaseReport, Review
from app.domain.ids import IdGenerator
from app.learning.changes import ChangeLog
from app.learning.db import learning_engine
from app.learning.drafts import AlreadyDecided, DraftStore, LessonDrafter
from app.learning.playbooks import LessonRefused, PlaybookStore
from app.store import Database
from tests.agent_support import T0, Story, build_story
from tests.helpers import FakeClock

pytestmark = pytest.mark.anyio


@pytest.fixture
async def story(tmp_path: Path) -> Story:
    db = Database(tmp_path / "world.db")
    await db.create_schema(fresh=True)
    return await build_story(db, IdGenerator(FakeClock()))


@pytest.fixture
async def stores(tmp_path: Path) -> AsyncIterator[tuple[DraftStore, PlaybookStore]]:
    engine = learning_engine(tmp_path / "learning.db")
    changes = ChangeLog(engine)
    drafts, playbooks = DraftStore(engine, changes), PlaybookStore(engine, changes)
    for store in (changes, drafts, playbooks):
        await store.create_schema()
    yield drafts, playbooks
    await engine.dispose()


def rejected(story: Story, reason: str = "A fumbled card, not testing.") -> CaseFile:
    return CaseFile(
        case_id="case_1",
        flag=story.flag,
        status="rejected",
        created_at=T0,
        updated_at=T0,
        model="scripted-model",
        report=CaseReport.model_validate(story.report()),
        review=Review(decision="reject", reason=reason, reviewed_at=T0),
    )


def drafter(story: Story, drafts: DraftStore, llm: LLMClient | None) -> LessonDrafter:
    return LessonDrafter(
        InMemoryBus(), drafts, story.events, story.accounts, lambda: (llm, "no key")
    )


def lesson_after_reading(text: str):  # type: ignore[no-untyped-def]
    def policy(request: Request):  # type: ignore[no-untyped-def]
        if not any(isinstance(item, ToolResult) for item in request.history):
            return call("get_case")
        return call("submit_lesson", playbook="general", lesson=text)

    return policy


async def test_the_drafter_reads_the_case_only_through_a_tool_and_keeps_a_snapshot(
    story: Story, stores: tuple[DraftStore, PlaybookStore]
) -> None:
    drafts, _ = stores
    llm = ScriptedLLM(lesson_after_reading("Weigh how many cards were tried."))

    draft = await drafter(story, drafts, llm).handle(rejected(story))

    assert draft is not None and draft.status == "waiting" and draft.problem is None
    assert (draft.text, draft.playbook) == ("Weigh how many cards were tried.", "general")
    first, second = llm.requests
    assert "Zib Fizzlewick" not in first.system and "fumbled" not in first.system
    assert all("fumbled" not in str(item) for item in first.history)  # only in the tool result
    [result] = [item for item in second.history if isinstance(item, ToolResult)]
    assert result.content["review"]["reason"] == "A fumbled card, not testing."
    assert {e["event_id"] for e in result.content["cited_events"]} >= {story.withdrawal.event_id}
    assert draft.case["accounts"] == [{"account_id": "acc_a", "display_name": "Zib Fizzlewick"}]
    assert "Zib Fizzlewick" in draft.world


async def test_an_ai_lesson_that_copies_the_customers_name_must_be_edited_first(
    story: Story, stores: tuple[DraftStore, PlaybookStore]
) -> None:
    drafts, playbooks = stores
    llm = ScriptedLLM(lesson_after_reading("Customers like Fizzlewick fumble cards."))
    draft = await drafter(story, drafts, llm).handle(rejected(story))
    assert draft is not None

    assert draft.status == "waiting"
    assert draft.problem is not None and "Fizzlewick" in draft.problem
    with pytest.raises(LessonRefused):
        await drafts.approve(draft.draft_id, playbooks, at=T0)
    done, lesson = await drafts.approve(
        draft.draft_id, playbooks, at=T0, text="Some customers fumble one card."
    )
    assert (done.status, done.note) == ("approved", "edited before approval")
    assert lesson.source == "draft" and lesson.case_id == "case_1"
    with pytest.raises(AlreadyDecided):
        await drafts.reject(draft.draft_id, at=T0)


async def test_a_failing_or_silent_model_leaves_the_draft_for_a_person(
    story: Story, stores: tuple[DraftStore, PlaybookStore]
) -> None:
    drafts, _ = stores

    class Broken:
        model, mode = "broken", "live"

        async def next_turn(self, *_: object) -> object:
            raise LLMError("503")

    failed = await drafter(story, drafts, Broken()).handle(rejected(story))  # type: ignore[arg-type]
    assert failed is not None and failed.status == "needs_writing"
    assert failed.problem == "the model failed: 503"

    await drafts.reject(failed.draft_id, at=T0, note="Nothing to learn.")
    silent = rejected(story).model_copy(update={"case_id": "case_2"})
    quiet = await drafter(story, drafts, ScriptedLLM(lambda _r: say("Hmm."))).handle(silent)
    assert quiet is not None and quiet.problem == "the model did not submit a lesson"


async def test_only_a_rejected_case_gets_a_draft_and_only_once(
    story: Story, stores: tuple[DraftStore, PlaybookStore]
) -> None:
    drafts, _ = stores
    worker = drafter(story, drafts, None)
    approved = rejected(story).model_copy(
        update={
            "status": "approved",
            "review": Review(decision="approve", reason="Yes.", reviewed_at=T0),
        }
    )

    assert await worker.handle(approved) is None
    first = await worker.handle(rejected(story))
    assert first is not None and first.problem == "no AI draft: no key"
    assert await worker.handle(rejected(story)) is None
    assert len(await drafts.list()) == 1
