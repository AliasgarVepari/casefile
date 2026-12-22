"""Playbooks: short lessons people approved, added to the live investigator's prompt
(docs/design.md, section 6).

One playbook per rule and one general one. Every change makes a new version, and any version can
be restored. A lesson is the one kind of text not written by this app's code that reaches the
system prompt, so it is accepted only from a person (who wrote or approved it), and code refuses
one that copies IDs, fingerprints, addresses or text from a case.
"""

import asyncio
import math
import re
import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, computed_field
from sqlalchemy import JSON, Column, Integer, MetaData, String, Table, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.learning.changes import ChangeLog
from app.store.db import UTCDateTime

PLAYBOOKS: dict[str, str] = {
    "R1": "R1 low-trade cash-out",
    "R2": "R2 linked new accounts",
    "R3": "R3 mirror trading",
    "R4": "R4 card testing",
    "R5": "R5 account takeover",
    "general": "General",
}
GENERAL = "general"
LESSON_MAX_CHARS = 300

LessonSource = Literal["person", "draft"]


class UnknownPlaybook(LookupError):
    pass


class UnknownLesson(LookupError):
    pass


class LessonRefused(ValueError):
    """The text cannot be a lesson: empty, too long, or it copies something from the world."""


class PlaybookFull(ValueError):
    """The change would take the playbook over its size limit."""


class Lesson(BaseModel):
    lesson_id: str
    text: str
    enabled: bool = True
    # Who wrote it: a person, or the AI (a draft a person approved, perhaps edited).
    source: LessonSource
    draft_id: str | None = None
    # The rejected case the draft was written from.
    case_id: str | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class Playbook(BaseModel):
    name: str
    title: str
    # 0: nothing written yet.
    version: int
    lessons: list[Lesson]
    created_at: AwareDatetime | None = None
    # What the change that made this version was.
    note: str = ""
    max_tokens: int

    @computed_field  # type: ignore[prop-decorator]
    @property
    def tokens(self) -> int:
        return playbook_tokens(self.lessons)


class VersionInfo(BaseModel):
    version: int
    created_at: AwareDatetime
    note: str
    lessons: int
    enabled: int


def lesson_tokens(text: str) -> int:
    """A rough count, four characters a token, plus the line it sits on."""
    return math.ceil(len(text) / 4) + 2


def playbook_tokens(lessons: Iterable[Lesson]) -> int:
    return sum(lesson_tokens(lesson.text) for lesson in lessons if lesson.enabled)


_ID = re.compile(r"\b[A-Za-z]+_[A-Za-z0-9_]*\d[A-Za-z0-9_]*\b")
_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


def check_lesson(text: str, world: Iterable[str] = ()) -> str:
    """The lesson as it will be stored (one line, trimmed), or LessonRefused with the reason.
    `world` holds text from the case it came from (display names and other strings)."""
    lesson = " ".join(text.split())
    if not lesson:
        raise LessonRefused("the lesson is empty")
    if len(lesson) > LESSON_MAX_CHARS:
        raise LessonRefused(f"the lesson is longer than {LESSON_MAX_CHARS} characters")
    found = _ID.search(lesson) or _IP.search(lesson)
    if found is not None:
        raise LessonRefused(
            f"the lesson contains an ID, fingerprint or address ({found.group()}); "
            "a lesson must be about the pattern, not one case"
        )
    lowered = lesson.casefold()
    for piece in world:
        if len(piece) >= 4 and piece.casefold() in lowered:
            raise LessonRefused(f"the lesson copies text from the case ({piece})")
    return lesson


_metadata = MetaData()
_versions = Table(
    "playbook_versions",
    _metadata,
    Column("name", String, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("lessons", JSON, nullable=False),
    Column("created_at", UTCDateTime, nullable=False),
    Column("note", String, nullable=False),
)


class PlaybookStore:
    def __init__(self, engine: AsyncEngine, changes: ChangeLog, *, max_tokens: int = 600) -> None:
        self._engine = engine
        self._changes = changes
        # Per playbook; enabled lessons only. A setting in the console.
        self.max_tokens = max_tokens
        self._lock = asyncio.Lock()
        # R1 to R5 and general, then one per rule approved from a proposal.
        self.titles: dict[str, str] = dict(PLAYBOOKS)

    def register(self, name: str, title: str) -> None:
        """A playbook for a rule approved from a proposal (its lessons start empty)."""
        general = self.titles.pop(GENERAL)
        self.titles[name] = title
        self.titles[GENERAL] = general

    async def create_schema(self) -> None:
        async with self._engine.begin() as connection:
            await connection.run_sync(_metadata.create_all)

    # --- reading ---

    async def current(self, name: str) -> Playbook:
        self._known(name)
        async with self._engine.connect() as connection:
            row = (
                await connection.execute(
                    select(_versions)
                    .where(_versions.c.name == name)
                    .order_by(_versions.c.version.desc())
                    .limit(1)
                )
            ).first()
        return self._playbook(name, row)

    async def all(self) -> list[Playbook]:
        return [await self.current(name) for name in self.titles]

    async def version(self, name: str, version: int) -> Playbook:
        self._known(name)
        async with self._engine.connect() as connection:
            row = (
                await connection.execute(
                    select(_versions).where(
                        (_versions.c.name == name) & (_versions.c.version == version)
                    )
                )
            ).first()
        if row is None:
            raise UnknownPlaybook(f"{name} has no version {version}")
        return self._playbook(name, row)

    async def versions(self, name: str) -> list[VersionInfo]:
        self._known(name)
        async with self._engine.connect() as connection:
            rows = (
                await connection.execute(
                    select(_versions)
                    .where(_versions.c.name == name)
                    .order_by(_versions.c.version.desc())
                )
            ).all()
        return [
            VersionInfo(
                version=row.version,
                created_at=row.created_at,
                note=row.note,
                lessons=len(row.lessons),
                enabled=sum(1 for lesson in row.lessons if lesson.get("enabled", True)),
            )
            for row in rows
        ]

    async def prompt_section(self, rule_id: str) -> tuple[str, dict[str, int]]:
        """The playbooks for a flag of this rule, as prompt text, and the versions used."""
        used: dict[str, int] = {}
        parts: list[str] = []
        for name in (rule_id, GENERAL) if rule_id in self.titles else (GENERAL,):
            playbook = await self.current(name)
            used[name] = playbook.version
            lines: list[str] = []
            budget = self.max_tokens
            for lesson in playbook.lessons:
                if not lesson.enabled:
                    continue
                budget -= lesson_tokens(lesson.text)
                if budget < 0:
                    break
                lines.append(f"- {lesson.text}")
            if lines:
                parts.append(f"{playbook.title} playbook (version {playbook.version}):")
                parts.extend(lines)
        if not parts:
            return "", used
        heading = (
            "\nPlaybooks: lessons people approved after reviewing earlier case files. Apply "
            "them where they fit; the evidence still decides, and every finding still needs "
            "its event IDs.\n"
        )
        return heading + "\n".join(parts) + "\n", used

    # --- changing (each change is a new version) ---

    async def add(
        self,
        name: str,
        text: str,
        *,
        at: datetime,
        source: LessonSource = "person",
        draft_id: str | None = None,
        case_id: str | None = None,
        world: Iterable[str] = (),
    ) -> Lesson:
        lesson = Lesson(
            lesson_id=f"lesson_{uuid.uuid4().hex[:12]}",
            text=check_lesson(text, world),
            source=source,
            draft_id=draft_id,
            case_id=case_id,
            created_at=at,
            updated_at=at,
        )
        async with self._lock:
            playbook = await self.current(name)
            how = "a person wrote it" if source == "person" else "approved from an AI draft"
            await self._write(
                playbook,
                [*playbook.lessons, lesson],
                at,
                f"added a lesson ({how})",
                before=None,
                after=lesson.text,
            )
        return lesson

    async def edit(
        self,
        name: str,
        lesson_id: str,
        *,
        at: datetime,
        text: str | None = None,
        enabled: bool | None = None,
    ) -> Lesson:
        async with self._lock:
            playbook = await self.current(name)
            old = _find(playbook, lesson_id)
            changes: dict[str, object] = {"updated_at": at}
            notes: list[str] = []
            if text is not None and " ".join(text.split()) != old.text:
                changes["text"] = check_lesson(text)
                notes.append("edited a lesson")
            if enabled is not None and enabled != old.enabled:
                changes["enabled"] = enabled
                notes.append("switched a lesson on" if enabled else "switched a lesson off")
            if not notes:
                return old
            new = old.model_copy(update=changes)
            lessons = [new if item.lesson_id == lesson_id else item for item in playbook.lessons]
            await self._write(
                playbook,
                lessons,
                at,
                " and ".join(notes),
                before=old.model_dump(mode="json", include={"text", "enabled"}),
                after=new.model_dump(mode="json", include={"text", "enabled"}),
            )
        return new

    async def delete(self, name: str, lesson_id: str, *, at: datetime) -> None:
        async with self._lock:
            playbook = await self.current(name)
            old = _find(playbook, lesson_id)
            lessons = [item for item in playbook.lessons if item.lesson_id != lesson_id]
            await self._write(
                playbook, lessons, at, "deleted a lesson", before=old.text, after=None
            )

    async def reorder(self, name: str, lesson_ids: list[str], *, at: datetime) -> Playbook:
        async with self._lock:
            playbook = await self.current(name)
            by_id = {lesson.lesson_id: lesson for lesson in playbook.lessons}
            if sorted(lesson_ids) != sorted(by_id):
                raise UnknownLesson("the new order must list every lesson of the playbook once")
            if lesson_ids == list(by_id):
                return playbook
            return await self._write(
                playbook,
                [by_id[lesson_id] for lesson_id in lesson_ids],
                at,
                "reordered the lessons",
                before=list(by_id),
                after=lesson_ids,
            )

    async def restore(self, name: str, version: int, *, at: datetime) -> Playbook:
        async with self._lock:
            playbook = await self.current(name)
            old = await self.version(name, version)
            return await self._write(
                playbook,
                old.lessons,
                at,
                f"restored version {version}",
                before=playbook.version,
                after=version,
            )

    # --- inside ---

    def _known(self, name: str) -> None:
        if name not in self.titles:
            raise UnknownPlaybook(f"no playbook {name}")

    def _playbook(self, name: str, row: object | None) -> Playbook:
        if row is None:
            return Playbook(
                name=name,
                title=self.titles[name],
                version=0,
                lessons=[],
                max_tokens=self.max_tokens,
            )
        return Playbook(
            name=name,
            title=self.titles[name],
            version=row.version,  # type: ignore[attr-defined]
            lessons=[Lesson.model_validate(item) for item in row.lessons],  # type: ignore[attr-defined]
            created_at=row.created_at,  # type: ignore[attr-defined]
            note=row.note,  # type: ignore[attr-defined]
            max_tokens=self.max_tokens,
        )

    async def _write(
        self,
        playbook: Playbook,
        lessons: list[Lesson],
        at: datetime,
        note: str,
        *,
        before: object,
        after: object,
    ) -> Playbook:
        tokens = playbook_tokens(lessons)
        if tokens > self.max_tokens and tokens > playbook.tokens:
            raise PlaybookFull(
                f"{playbook.title} would be about {tokens} tokens, over its limit of "
                f"{self.max_tokens}; switch off or shorten a lesson first"
            )
        version = playbook.version + 1
        async with self._engine.begin() as connection:
            await connection.execute(
                _versions.insert().values(
                    name=playbook.name,
                    version=version,
                    lessons=[lesson.model_dump(mode="json") for lesson in lessons],
                    created_at=at,
                    note=note,
                )
            )
        await self._changes.record(
            at,
            "playbook",
            playbook.name,
            f"{playbook.title} version {version}: {note}",
            before=before,
            after=after,
        )
        return await self.current(playbook.name)


def _find(playbook: Playbook, lesson_id: str) -> Lesson:
    for lesson in playbook.lessons:
        if lesson.lesson_id == lesson_id:
            return lesson
    raise UnknownLesson(f"{playbook.title} has no lesson {lesson_id}")
