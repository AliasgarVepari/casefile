"""The console's API (docs/design.md, section 8): settings, playbooks, lesson drafts, memory and
the change log. No login, by the owner's decision: anyone who can open the site can change
these. Every change is in the change log."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.console import Console
from app.console.settings import BadValue, SettingView, UnknownSetting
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
    if isinstance(error, UnknownPlaybook | UnknownLesson | UnknownDraft | UnknownSetting):
        return HTTPException(404, str(error))
    if isinstance(error, PlaybookFull | AlreadyDecided):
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
