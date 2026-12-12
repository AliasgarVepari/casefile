from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict

RuleId = Literal["R1", "R2", "R3", "R4", "R5"]
FlagStatus = Literal["open", "superseded", "closed"]


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @property
    def rank(self) -> int:
        return _RANK[self]


_RANK = {Severity.LOW: 0, Severity.MEDIUM: 1, Severity.HIGH: 2}


class Flag(BaseModel):
    """A rule's suspicion about a group of accounts, waiting to be investigated."""

    model_config = ConfigDict(frozen=True)

    flag_id: str
    rule_id: RuleId
    account_ids: list[str]
    triggering_event_ids: list[str]
    severity: Severity
    # One plain sentence built from the evidence by the rule, never by a model.
    reason: str
    created_at: AwareDatetime
    status: FlagStatus = "open"
    # Flags this one replaced: the same rule and accounts, now with stronger evidence.
    supersedes: list[str] = []
