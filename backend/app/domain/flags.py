from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints

# R1 to R5 are code; N1, N2 and on are rules a person approved from an AI proposal, kept as
# data (docs/design.md, section 7).
BuiltinRuleId = Literal["R1", "R2", "R3", "R4", "R5"]
BUILTIN_RULES: tuple[BuiltinRuleId, ...] = ("R1", "R2", "R3", "R4", "R5")
RULE_ID_PATTERN = r"^(R[1-5]|N[1-9][0-9]{0,3})$"
RuleId = Annotated[str, StringConstraints(pattern=RULE_ID_PATTERN)]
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
