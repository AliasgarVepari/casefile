"""Checks a submitted case file against the event store. Plain code: the model is not trusted.

A case file is rejected if it does not match the schema (including the typology and action
enums), cites an event that does not exist or belongs to an account the case does not name,
names an account that does not exist, is not about any flagged account, or recommends holding a
withdrawal without citing one. The errors are written for the model to read, since it gets one
chance to repair them.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from app.domain.cases import CaseReport
from app.domain.events import EventType
from app.domain.flags import Flag
from app.store import AccountStore, EventStore


@dataclass(frozen=True)
class Checked:
    report: CaseReport | None
    errors: list[str] = field(default_factory=list)


def schema_errors(error: ValidationError) -> list[str]:
    """Pydantic's errors as short lines a model can act on: `field.path: problem`."""
    messages = []
    for problem in error.errors():
        where = ".".join(str(part) for part in problem["loc"]) or "case file"
        messages.append(f"{where}: {problem['msg']}")
    return messages


class CaseValidator:
    def __init__(self, events: EventStore, accounts: AccountStore) -> None:
        self._events = events
        self._accounts = accounts

    async def check(self, submitted: Mapping[str, Any], flag: Flag) -> Checked:
        try:
            report = CaseReport.model_validate(dict(submitted))
        except ValidationError as error:
            return Checked(None, schema_errors(error))

        errors: list[str] = []
        cited_accounts = set(report.account_ids)
        for account_id in sorted(cited_accounts):
            if await self._accounts.get(account_id) is None:
                errors.append(f"account_ids: account {account_id} does not exist")
        if not cited_accounts & set(flag.account_ids):
            flagged = ", ".join(flag.account_ids)
            errors.append(f"account_ids: the case must include a flagged account ({flagged})")

        cited = report.cited_event_ids()
        found = {event.event_id: event for event in await self._events.get_many(cited)}
        for event_id in sorted(cited):
            event = found.get(event_id)
            if event is None:
                errors.append(f"event {event_id} does not exist")
            elif event.account_id not in cited_accounts:
                errors.append(
                    f"event {event_id} belongs to account {event.account_id}, "
                    "which is not in account_ids"
                )

        if report.recommended_action == "hold_withdrawal" and not any(
            event.type == EventType.WITHDRAWAL_REQUESTED for event in found.values()
        ):
            errors.append(
                "recommended_action: hold_withdrawal must cite the withdrawal_requested event "
                "to hold"
            )

        if errors:
            return Checked(None, errors)
        timeline = sorted(report.timeline, key=lambda entry: entry.time)
        return Checked(report.model_copy(update={"timeline": timeline}))
