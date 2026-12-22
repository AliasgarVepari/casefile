"""A person approves or rejects a case file. Only an approval applies the recommended action."""

# The queue tests' fixtures are reused here, which ruff reads as redefinitions.
# ruff: noqa: F811

import asyncio
from datetime import timedelta

import pytest

from app.bus.topics import CASES
from app.cases.queue import CaseNotFound
from app.cases.review import NotReviewable, ReasonRequired, Reviews, actions_for
from app.domain.cases import CaseFile, CaseReport
from app.domain.events import Login, new_event
from app.domain.ids import IdGenerator
from app.store import ActionStore
from tests.agent_support import Story
from tests.test_investigation_queue import Harness, db, harness, story  # noqa: F401

pytestmark = pytest.mark.anyio


def report(story: Story, **changes: object) -> CaseReport:
    return CaseReport.model_validate(story.report(**changes))


async def test_holding_a_withdrawal_holds_each_cited_withdrawal(story: Story) -> None:
    actions = actions_for(report(story), [story.deposit, story.login, story.withdrawal])

    assert [(a.kind, a.account_id, a.event_id) for a in actions] == [
        ("hold_withdrawal", "acc_a", story.withdrawal.event_id)
    ]


async def test_account_actions_apply_to_every_account_in_the_report(story: Story) -> None:
    for kind in ("restrict_account", "request_documents", "monitor", "escalate"):
        actions = actions_for(
            report(story, account_ids=["acc_a", "acc_b"], recommended_action=kind), []
        )
        assert [(a.kind, a.account_id, a.event_id) for a in actions] == [
            (kind, "acc_a", None),
            (kind, "acc_b", None),
        ]


async def test_no_action_applies_nothing(story: Story) -> None:
    assert actions_for(report(story, recommended_action="no_action"), [story.withdrawal]) == []


async def test_a_withdrawal_on_another_account_is_not_held(story: Story) -> None:
    elsewhere = story.withdrawal.model_copy(update={"event_id": "evt_other", "account_id": "acc_z"})
    login = new_event(
        IdGenerator(),
        "acc_a",
        story.withdrawal.occurred_at,
        Login(device_fp="d", ip="i", country="GB"),
    )

    actions = actions_for(report(story), [elsewhere, login, story.withdrawal])

    assert [a.event_id for a in actions] == [story.withdrawal.event_id]


async def finished(harness: Harness) -> tuple[CaseFile, Reviews, ActionStore]:
    queue = harness.start()
    await harness.publish(harness.flag(1))
    case = await harness.case("flg_1", "awaiting_review")
    actions = ActionStore(harness.db)
    return case, Reviews(queue, harness.story.events, actions, clock=harness.clock), actions


async def test_an_investigation_records_when_it_finished(harness: Harness) -> None:
    harness.start()
    harness.clock.advance(3)

    await harness.publish(harness.flag(1))
    case = await harness.case("flg_1", "awaiting_review")

    assert case.finished_at == harness.clock()
    assert case.finished_at is not None and case.finished_at >= case.created_at


async def test_approving_applies_the_action_and_records_the_decision(
    harness: Harness,
) -> None:
    case, reviews, actions = await finished(harness)
    updates = harness.bus.subscribe(CASES, name="watcher")
    harness.clock.advance(60)

    reviewed = await reviews.review(case.case_id, "approve", "  Clear cash-out.  ")

    assert reviewed.status == "approved"
    assert reviewed.report == case.report
    assert reviewed.finished_at == case.finished_at
    assert reviewed.review is not None
    assert reviewed.review.decision == "approve"
    assert reviewed.review.reason == "Clear cash-out."
    assert reviewed.review.reviewed_at == harness.clock()
    held = [(a.kind, a.event_id) for a in reviewed.review.actions]
    assert held == [("hold_withdrawal", harness.story.withdrawal.event_id)]
    assert await actions.withdrawal_held(harness.story.withdrawal.event_id)
    assert [a.case_id for a in await actions.for_account("acc_a")] == [case.case_id]
    assert await harness.cases.get(case.case_id) == reviewed
    async with asyncio.timeout(2):
        assert (await anext(aiter(updates))) == reviewed


async def test_rejecting_applies_nothing(harness: Harness) -> None:
    case, reviews, actions = await finished(harness)

    with pytest.raises(ReasonRequired):
        await reviews.review(case.case_id, "reject", "  ")
    reviewed = await reviews.review(case.case_id, "reject", " A salary withdrawal. ")

    assert reviewed.status == "rejected"
    assert reviewed.review is not None
    assert reviewed.review.reason == "A salary withdrawal."
    assert reviewed.review.actions == []
    assert not await actions.withdrawal_held(harness.story.withdrawal.event_id)
    assert await actions.for_account("acc_a") == []


async def test_only_a_case_awaiting_review_can_be_reviewed(harness: Harness) -> None:
    case, reviews, _ = await finished(harness)
    await reviews.review(case.case_id, "reject", "Not fraud.")

    with pytest.raises(NotReviewable):
        await reviews.review(case.case_id, "approve", None)
    with pytest.raises(CaseNotFound):
        await reviews.review("case_nope", "approve", None)


async def test_a_queued_case_cannot_be_reviewed(harness: Harness) -> None:
    queue = harness.start(llm=None)
    await harness.publish(harness.flag(1))
    case = await harness.case("flg_1", "queued")
    reviews = Reviews(queue, harness.story.events, ActionStore(harness.db), clock=harness.clock)

    with pytest.raises(NotReviewable):
        await reviews.review(case.case_id, "approve", None)


async def test_a_superseded_flag_does_not_undo_a_review(harness: Harness) -> None:
    case, reviews, _ = await finished(harness)
    await reviews.review(case.case_id, "approve", None)

    await harness.publish(case.flag.model_copy(update={"status": "superseded"}))
    await asyncio.sleep(0.05)

    stored = await harness.cases.get(case.case_id)
    assert stored is not None
    assert stored.status == "approved"
    assert stored.flag.status == "superseded"
    assert stored.review is not None


async def test_review_time_is_not_the_finish_time(harness: Harness) -> None:
    case, reviews, _ = await finished(harness)
    harness.clock.advance(300)

    reviewed = await reviews.review(case.case_id, "approve", None)

    assert reviewed.finished_at == case.finished_at
    assert reviewed.updated_at - case.updated_at == timedelta(seconds=300)
