"""The console's API (docs/design.md, section 8): settings, playbooks, lesson drafts, memory,
rules, rule proposals, backtests and the change log. No login, by the owner's decision: anyone
who can open the site can change these. Every change is in the change log."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.console import Console
from app.console.settings import BadValue, SettingView, UnknownSetting
from app.detection.language import (
    COMMON_FIELDS,
    FIELDS,
    MAX_CONDITIONS,
    MAX_HIGH_IF,
    MAX_TESTS,
    MAX_WINDOW_S,
    DefinitionRefused,
    FieldInfo,
)
from app.learning.backtest import BacktestResult
from app.learning.changes import Area, Change
from app.learning.drafts import AlreadyDecided, Draft, DraftStatus, UnknownDraft
from app.learning.memory import MemoryRecord
from app.learning.playbooks import (
    LESSON_MAX_CHARS,
    Lesson,
    LessonRefused,
    Playbook,
    PlaybookFull,
    UnknownLesson,
    UnknownPlaybook,
    VersionInfo,
)
from app.learning.proposals import (
    TRIGGER_RANGES,
    ChangeDecided,
    Proposal,
    ProposalStatus,
    RoundBusy,
    Schedule,
    TriggerKind,
    UnknownProposal,
    round_due_in,
)
from app.learning.proposals import (
    Change as ProposedChange,
)
from app.learning.rules import DryRun, Mode, RuleRefused, RuleVersion, UnknownRule
from app.runtime import Runtime

router = APIRouter(prefix="/console")


def _console(request: Request) -> Console:
    console: Console | None = getattr(request.app.state, "console", None)
    if console is None:
        raise HTTPException(503, "the console is not running")
    return console


def _runtime(request: Request) -> Runtime | None:
    return getattr(request.app.state, "runtime", None)


def _refused(error: Exception) -> HTTPException:
    # UnknownPlaybook, UnknownLesson, UnknownDraft, UnknownSetting, UnknownRule and the rest.
    if isinstance(error, LookupError):
        return HTTPException(404, str(error))
    if isinstance(error, PlaybookFull | AlreadyDecided | ChangeDecided | RoundBusy):
        return HTTPException(409, str(error))
    return HTTPException(422, str(error))


_EXPECTED = (
    UnknownPlaybook,
    UnknownLesson,
    UnknownDraft,
    UnknownSetting,
    PlaybookFull,
    AlreadyDecided,
    LessonRefused,
    BadValue,
    UnknownRule,
    UnknownProposal,
    ChangeDecided,
    RoundBusy,
    RuleRefused,
    DefinitionRefused,
)

# --- settings ---


class SettingValue(BaseModel):
    value: float


@router.get("/settings")
async def settings(request: Request) -> list[SettingView]:
    return _console(request).settings.views()


@router.put("/settings/{name}")
async def set_setting(name: str, body: SettingValue, request: Request) -> SettingView:
    try:
        return await _console(request).set(name, body.value, _runtime(request))
    except _EXPECTED as error:
        raise _refused(error) from None


@router.delete("/settings/{name}")
async def reset_setting(name: str, request: Request) -> SettingView:
    """Back to the value from the environment, or the code's default."""
    try:
        return await _console(request).reset(name, _runtime(request))
    except _EXPECTED as error:
        raise _refused(error) from None


# --- playbooks ---

LessonText = Annotated[str, Field(min_length=1, max_length=LESSON_MAX_CHARS * 2)]


class NewLesson(BaseModel):
    text: LessonText


class LessonChange(BaseModel):
    text: LessonText | None = None
    enabled: bool | None = None


class Order(BaseModel):
    lesson_ids: list[str]


class Restore(BaseModel):
    version: int


@router.get("/playbooks")
async def playbooks(request: Request) -> list[Playbook]:
    return await _console(request).playbooks.all()


@router.get("/playbooks/{name}")
async def playbook(name: str, request: Request) -> Playbook:
    try:
        return await _console(request).playbooks.current(name)
    except _EXPECTED as error:
        raise _refused(error) from None


@router.get("/playbooks/{name}/versions")
async def versions(name: str, request: Request) -> list[VersionInfo]:
    try:
        return await _console(request).playbooks.versions(name)
    except _EXPECTED as error:
        raise _refused(error) from None


@router.get("/playbooks/{name}/versions/{version}")
async def version(name: str, version: int, request: Request) -> Playbook:
    try:
        return await _console(request).playbooks.version(name, version)
    except _EXPECTED as error:
        raise _refused(error) from None


@router.post("/playbooks/{name}/lessons", status_code=201)
async def add_lesson(name: str, body: NewLesson, request: Request) -> Lesson:
    console = _console(request)
    try:
        return await console.playbooks.add(name, body.text, at=console.now())
    except _EXPECTED as error:
        raise _refused(error) from None


@router.patch("/playbooks/{name}/lessons/{lesson_id}")
async def change_lesson(name: str, lesson_id: str, body: LessonChange, request: Request) -> Lesson:
    console = _console(request)
    try:
        return await console.playbooks.edit(
            name, lesson_id, at=console.now(), text=body.text, enabled=body.enabled
        )
    except _EXPECTED as error:
        raise _refused(error) from None


@router.delete("/playbooks/{name}/lessons/{lesson_id}", status_code=204)
async def delete_lesson(name: str, lesson_id: str, request: Request) -> None:
    console = _console(request)
    try:
        await console.playbooks.delete(name, lesson_id, at=console.now())
    except _EXPECTED as error:
        raise _refused(error) from None


@router.put("/playbooks/{name}/order")
async def reorder(name: str, body: Order, request: Request) -> Playbook:
    console = _console(request)
    try:
        return await console.playbooks.reorder(name, body.lesson_ids, at=console.now())
    except _EXPECTED as error:
        raise _refused(error) from None


@router.post("/playbooks/{name}/restore")
async def restore(name: str, body: Restore, request: Request) -> Playbook:
    console = _console(request)
    try:
        return await console.playbooks.restore(name, body.version, at=console.now())
    except _EXPECTED as error:
        raise _refused(error) from None


# --- lesson drafts ---


class Approval(BaseModel):
    # A person's edit of the draft; the draft's own text when left out.
    text: LessonText | None = None
    playbook: str | None = None


class Refusal(BaseModel):
    note: Annotated[str, Field(max_length=500)] | None = None


class Approved(BaseModel):
    draft: Draft
    lesson: Lesson


@router.get("/drafts")
async def drafts(
    request: Request,
    status: DraftStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[Draft]:
    return await _console(request).drafts.list(status, limit)


@router.get("/drafts/{draft_id}")
async def draft(draft_id: str, request: Request) -> Draft:
    try:
        return await _console(request).drafts.get(draft_id)
    except _EXPECTED as error:
        raise _refused(error) from None


@router.post("/drafts/{draft_id}/approve")
async def approve(draft_id: str, body: Approval, request: Request) -> Approved:
    console = _console(request)
    try:
        done, lesson = await console.drafts.approve(
            draft_id, console.playbooks, at=console.now(), text=body.text, playbook=body.playbook
        )
    except _EXPECTED as error:
        raise _refused(error) from None
    return Approved(draft=done, lesson=lesson)


@router.post("/drafts/{draft_id}/reject")
async def reject(draft_id: str, body: Refusal, request: Request) -> Draft:
    console = _console(request)
    try:
        return await console.drafts.reject(draft_id, at=console.now(), note=body.note)
    except _EXPECTED as error:
        raise _refused(error) from None


# --- memory and the change log ---


class MemoryPage(BaseModel):
    records: list[MemoryRecord]
    total: int
    # Whether memory is on in this world.
    enabled: bool


@router.get("/memory")
async def memory(
    request: Request,
    rule: str | None = None,
    decision: Literal["approve", "reject", "none"] | None = None,
    reviewer: Literal["person", "simulated"] | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MemoryPage:
    """Past cases, newest first. `q` searches the flag reason, the typology, the action and
    the reviewer's reason."""
    runtime = _runtime(request)
    store = None if runtime is None else runtime.memory
    if store is None:
        return MemoryPage(records=[], total=0, enabled=False)
    found = await store.all(rule)
    if decision is not None:
        wanted = None if decision == "none" else decision
        found = [r for r in found if r.decision == wanted]
    if reviewer is not None:
        found = [r for r in found if r.reviewer == reviewer]
    if q:
        needle = q.casefold()
        found = [r for r in found if needle in _searchable(r)]
    found.sort(key=lambda r: r.investigated_at, reverse=True)
    return MemoryPage(records=found[offset : offset + limit], total=len(found), enabled=True)


def _searchable(record: MemoryRecord) -> str:
    parts: list[Any] = [
        record.case_id,
        record.flag_reason,
        record.typology,
        record.recommended_action,
        record.reason or "",
    ]
    return " ".join(str(part) for part in parts).casefold()


@router.get("/changes")
async def changes(
    request: Request,
    area: Area | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[Change]:
    return await _console(request).changes.recent(limit, area)


# --- rules ---


class RuleSummary(RuleVersion):
    # What it would have flagged in dry run, all told (the newest are kept).
    dry_runs: int = 0


class ModeChange(BaseModel):
    mode: Mode


class RuleEdit(BaseModel):
    definition: dict[str, Any]


class DryRuns(BaseModel):
    dry_runs: list[DryRun]
    total: int


class Language(BaseModel):
    """What the rule editor offers: the fields per event type and the limits."""

    fields: dict[str, dict[str, FieldInfo]]
    common: dict[str, FieldInfo]
    max_window_s: float
    max_conditions: int
    max_high_if: int
    max_tests: int


@router.get("/rules")
async def rules(request: Request) -> list[RuleSummary]:
    console = _console(request)
    found = []
    for rule in console.rules.all():
        total = 0
        if rule.kind == "data":
            total = (await console.rules.dry_runs(rule.rule_id, limit=1))[1]
        found.append(RuleSummary(**rule.model_dump(), dry_runs=total))
    return found


@router.get("/rules/language")
async def language() -> Language:
    return Language(
        fields={event.value: dict(fields) for event, fields in FIELDS.items()},
        common=COMMON_FIELDS,
        max_window_s=MAX_WINDOW_S,
        max_conditions=MAX_CONDITIONS,
        max_high_if=MAX_HIGH_IF,
        max_tests=MAX_TESTS,
    )


@router.get("/rules/{rule_id}/versions")
async def rule_versions(rule_id: str, request: Request) -> list[RuleVersion]:
    try:
        return await _console(request).rules.versions(rule_id)
    except _EXPECTED as error:
        raise _refused(error) from None


@router.post("/rules/{rule_id}/mode")
async def rule_mode(rule_id: str, body: ModeChange, request: Request) -> RuleVersion:
    try:
        return await _console(request).set_rule_mode(rule_id, body.mode, _runtime(request))
    except _EXPECTED as error:
        raise _refused(error) from None


@router.put("/rules/{rule_id}")
async def edit_rule(rule_id: str, body: RuleEdit, request: Request) -> RuleVersion:
    try:
        return await _console(request).edit_rule(rule_id, body.definition, _runtime(request))
    except _EXPECTED as error:
        raise _refused(error) from None


@router.post("/rules/{rule_id}/restore")
async def restore_rule(rule_id: str, body: Restore, request: Request) -> RuleVersion:
    try:
        return await _console(request).restore_rule(rule_id, body.version, _runtime(request))
    except _EXPECTED as error:
        raise _refused(error) from None


@router.get("/rules/{rule_id}/dry-runs")
async def rule_dry_runs(
    rule_id: str, request: Request, limit: Annotated[int, Query(ge=1, le=500)] = 50
) -> DryRuns:
    try:
        found, total = await _console(request).rules.dry_runs(rule_id, limit=limit)
    except _EXPECTED as error:
        raise _refused(error) from None
    return DryRuns(dry_runs=found, total=total)


# --- collected data and backtests ---


class CollectedView(BaseModel):
    events: int
    accounts: int
    cases: int
    max_events: int
    first_event_at: str | None
    last_event_at: str | None
    # Ever collected: they only go up, and the proposal triggers count from them.
    totals: dict[str, int]


class BacktestRequest(BaseModel):
    kind: Literal["new_rule", "edit_rule", "threshold", "switch_off"]
    rule_id: str | None = None
    definition: dict[str, Any] | None = None
    setting: str | None = None
    value: float | None = None


@router.get("/collected")
async def collected(request: Request) -> CollectedView:
    console = _console(request)
    return CollectedView(
        **await console.collected.counts(), totals=await console.collected.totals()
    )


@router.post("/backtest")
async def backtest(body: BacktestRequest, request: Request) -> BacktestResult:
    try:
        return await _console(request).backtest(
            body.kind,
            rule_id=body.rule_id,
            definition=body.definition,
            setting=body.setting,
            value=body.value,
        )
    except _EXPECTED as error:
        raise _refused(error) from None


# --- rule proposals ---


class RoundView(BaseModel):
    running: bool
    # The last round's problem, when it had one (no model, the model failed).
    problem: str | None
    schedule: Schedule
    progress: float
    due_in: str
    unit: str
    rounds_left_today: int
    ranges: dict[str, tuple[float, float, str]]


class ScheduleChange(BaseModel):
    trigger: TriggerKind
    every: float


class Decision(BaseModel):
    definition: dict[str, Any] | None = None
    value: float | None = None
    mode: Mode = "dry_run"
    note: str | None = Field(default=None, max_length=500)


class ChangeRefusal(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class Decided(BaseModel):
    proposal: Proposal
    change: ProposedChange


async def _round_view(console: Console) -> RoundView:
    totals = await console.collected.totals()
    now = console.now()
    schedule = await console.proposals.schedule(now, totals)
    return RoundView(
        running=console.round_running,
        problem=console.last_round_problem,
        schedule=schedule,
        progress=schedule.progress(now, totals),
        due_in=round_due_in(schedule, now, totals),
        unit=TRIGGER_RANGES[schedule.trigger][2],
        rounds_left_today=console.proposal_budget.remaining(),
        ranges={k: v for k, v in TRIGGER_RANGES.items()},
    )


@router.get("/proposals")
async def proposals(
    request: Request,
    status: ProposalStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[Proposal]:
    return await _console(request).proposals.recent(status, limit)


@router.get("/proposals/round")
async def proposal_round(request: Request) -> RoundView:
    return await _round_view(_console(request))


@router.put("/proposals/schedule")
async def proposal_schedule(body: ScheduleChange, request: Request) -> RoundView:
    console = _console(request)
    try:
        await console.proposals.set_schedule(
            body.trigger,
            body.every,
            now=console.now(),
            totals=await console.collected.totals(),
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return await _round_view(console)


@router.post("/proposals/run", status_code=202)
async def run_proposals(request: Request) -> RoundView:
    console = _console(request)
    if console.proposal_budget.remaining() <= 0:
        raise HTTPException(409, "today's rounds of rule proposals are used up")
    if not console.start_round("manual", _runtime(request)):
        raise HTTPException(409, "a round of rule proposals is already running")
    return await _round_view(console)


@router.get("/proposals/{proposal_id}")
async def proposal(proposal_id: str, request: Request) -> Proposal:
    try:
        return await _console(request).proposals.get(proposal_id)
    except _EXPECTED as error:
        raise _refused(error) from None


@router.post("/proposals/{proposal_id}/changes/{change_id}/approve")
async def approve_change(
    proposal_id: str, change_id: str, body: Decision, request: Request
) -> Decided:
    try:
        proposal, change = await _console(request).approve_change(
            proposal_id,
            change_id,
            _runtime(request),
            definition=body.definition,
            value=body.value,
            mode=body.mode,
            note=body.note,
        )
    except (*_EXPECTED, LookupError) as error:
        raise _refused(error) from None
    return Decided(proposal=proposal, change=change)


@router.post("/proposals/{proposal_id}/changes/{change_id}/reject")
async def reject_change(
    proposal_id: str, change_id: str, body: ChangeRefusal, request: Request
) -> Decided:
    try:
        proposal, change = await _console(request).reject_change(
            proposal_id, change_id, note=body.note
        )
    except (*_EXPECTED, LookupError) as error:
        raise _refused(error) from None
    return Decided(proposal=proposal, change=change)
