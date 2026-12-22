"""Case files: what the agent concludes about a flag, and everything needed to check it.

A `CaseReport` is what the model submits. It is only accepted after `app.agent.validator`
has checked every cited event against the event store. A `CaseFile` wraps it with the flag,
the investigation's status and its trace.
"""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    computed_field,
)

from app.domain.flags import Flag

# The case file typologies (brief, section 8). "no_fraud_found" is the answer for look-alikes.
Typology = Literal[
    "low_trade_cashout",
    "bonus_abuse",
    "mirror_trading",
    "card_testing",
    "account_takeover",
    # Added with rule proposals (M14): patterns only a rule approved from a proposal flags.
    "hedging_ring",
    "structuring",
    "multi_accounting",
    "no_fraud_found",
]
RecommendedAction = Literal[
    "no_action",
    "monitor",
    "request_documents",
    "hold_withdrawal",
    "restrict_account",
    "escalate",
]

# queued: waiting for an investigator. investigating: one is running.
# awaiting_review: a validated case file is ready for a human.
# needs_manual: the investigation failed or its case file was rejected; show the raw flag.
# rate_limited: the provider refused the request (quota spent).
# superseded: a stronger flag on the same accounts replaced this one before it was finished.
# approved / rejected: a person decided. Only an approval applies the recommended action.
CaseStatus = Literal[
    "queued",
    "investigating",
    "awaiting_review",
    "needs_manual",
    "rate_limited",
    "superseded",
    "approved",
    "rejected",
]
Decision = Literal["approve", "reject"]
# live: a real model ran now. recorded: a replay of an earlier run (shown as "recorded run").
# scripted: the deterministic fake model, used by tests.
CaseMode = Literal["live", "recorded", "scripted"]


def _assume_utc(value: Any) -> Any:
    """Models often leave the zone off a timestamp. Every time in this app is UTC."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value  # left for the normal validation error
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


UtcTime = Annotated[AwareDatetime, BeforeValidator(_assume_utc)]
EventIds = Annotated[list[str], Field(min_length=1, max_length=50)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TimelineEntry(_Strict):
    time: UtcTime
    description: Annotated[str, Field(min_length=1, max_length=300)]
    event_ids: EventIds


class Finding(_Strict):
    claim: Annotated[str, Field(min_length=1, max_length=500)]
    evidence_event_ids: EventIds


class CaseReport(_Strict):
    """The model's conclusions. Every field is checked before anyone sees it."""

    account_ids: Annotated[list[str], Field(min_length=1, max_length=20)]
    summary: Annotated[str, Field(min_length=1, max_length=800)]
    timeline: Annotated[list[TimelineEntry], Field(min_length=1, max_length=40)]
    findings: Annotated[list[Finding], Field(min_length=1, max_length=20)]
    typology: Typology
    innocent_explanation: Annotated[str, Field(min_length=1, max_length=800)]
    confidence: Annotated[float, Field(ge=0, le=1)]
    recommended_action: RecommendedAction

    def cited_event_ids(self) -> set[str]:
        cited = {e for entry in self.timeline for e in entry.event_ids}
        cited.update(e for finding in self.findings for e in finding.evidence_event_ids)
        return cited


TraceKind = Literal["model", "tool", "validation"]


class TraceEntry(BaseModel):
    """One step of an investigation: a model turn, a tool call or a validation."""

    model_config = ConfigDict(frozen=True)

    kind: TraceKind
    name: str
    arguments: dict[str, Any] = {}
    # A short description of the result, not the result itself.
    summary: str = ""
    duration_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    error: str | None = None


class AppliedAction(BaseModel):
    """A simulated action taken on an approved case: one account, or one withdrawal."""

    model_config = ConfigDict(frozen=True)

    kind: RecommendedAction
    account_id: str
    # The withdrawal held, for hold_withdrawal.
    event_id: str | None = None


class Review(BaseModel):
    model_config = ConfigDict(frozen=True)

    decision: Decision
    reason: str | None = None
    reviewed_at: AwareDatetime
    actions: list[AppliedAction] = []


class CaseFile(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    flag: Flag
    status: CaseStatus
    created_at: AwareDatetime
    updated_at: AwareDatetime
    mode: CaseMode | None = None
    model: str | None = None
    report: CaseReport | None = None
    # Why the case needs manual investigation, or what the validator rejected.
    errors: list[str] = []
    trace: list[TraceEntry] = []
    # The playbook versions in the investigator's prompt, by playbook (docs/design.md, s. 6).
    playbooks: dict[str, int] = {}
    # When the investigation ended, whatever its outcome. A review does not change it.
    finished_at: AwareDatetime | None = None
    review: Review | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def flag_id(self) -> str:
        return self.flag.flag_id
