"""A person's decision on a case file (brief, section 9).

The agent only recommends. Its recommended action is applied, as a simulated action, only when
a person approves; a rejection applies nothing. Either way the decision is stored with the case.
"""

from collections.abc import Sequence
from typing import Any

from app.cases.queue import InvestigationQueue
from app.domain.cases import AppliedAction, CaseFile, CaseReport, Decision, Review
from app.domain.clock import Clock, utcnow
from app.domain.events import Event
from app.store import ActionStore, EventStore

REASON_MAX = 500


class ReasonRequired(ValueError):
    """A rejection must say why: the lesson drafted from it starts from the reason."""


class NotReviewable(Exception):
    """Only a case file awaiting review can be approved or rejected."""


def actions_for(report: CaseReport, cited: Sequence[Event]) -> list[AppliedAction]:
    """What approving this report does. A hold applies to each withdrawal the report cites on
    its own accounts (the validator makes sure there is one); every other action applies to
    each account in the report."""
    kind = report.recommended_action
    if kind == "no_action":
        return []
    if kind == "hold_withdrawal":
        accounts = set(report.account_ids)
        return [
            AppliedAction(kind=kind, account_id=event.account_id, event_id=event.event_id)
            for event in sorted(cited, key=lambda e: e.event_id)
            if event.type == "withdrawal_requested" and event.account_id in accounts
        ]
    return [AppliedAction(kind=kind, account_id=account) for account in report.account_ids]


class Reviews:
    def __init__(
        self,
        queue: InvestigationQueue,
        events: EventStore,
        actions: ActionStore,
        *,
        clock: Clock = utcnow,
    ) -> None:
        self._queue = queue
        self._events = events
        self._actions = actions
        self._clock = clock

    async def review(self, case_id: str, decision: Decision, reason: str | None) -> CaseFile:
        """Raises CaseNotFound, or NotReviewable if the case is not awaiting review."""
        reason = (reason or "").strip()[:REASON_MAX] or None

        async def decide(case: CaseFile) -> dict[str, Any]:
            if case.status != "awaiting_review" or case.report is None:
                raise NotReviewable(case.status)
            if decision == "reject" and reason is None:
                raise ReasonRequired("say why you reject it: a lesson is drafted from the reason")
            now = self._clock()
            actions: list[AppliedAction] = []
            if decision == "approve":
                cited = await self._events.get_many(case.report.cited_event_ids())
                actions = actions_for(case.report, cited)
                await self._actions.apply(case.case_id, actions, now)
            review = Review(decision=decision, reason=reason, reviewed_at=now, actions=actions)
            return {"status": "approved" if decision == "approve" else "rejected", "review": review}

        return await self._queue.modify(case_id, decide)
