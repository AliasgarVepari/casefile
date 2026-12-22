"""Playbooks (docs/design.md, section 6): versioned lessons, checked by code, in the prompt."""

from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest

from app.learning.changes import ChangeLog
from app.learning.db import learning_engine
from app.learning.playbooks import (
    LessonRefused,
    PlaybookFull,
    PlaybookStore,
    UnknownLesson,
    UnknownPlaybook,
    check_lesson,
)
from tests.agent_support import T0

pytestmark = pytest.mark.anyio

LESSON = "Before calling card testing, check whether every failed attempt used the same card."


@pytest.fixture
async def stores(tmp_path: Path) -> AsyncIterator[tuple[PlaybookStore, ChangeLog]]:
    engine = learning_engine(tmp_path / "learning.db")
    changes = ChangeLog(engine)
    playbooks = PlaybookStore(engine, changes)
    await changes.create_schema()
    await playbooks.create_schema()
    yield playbooks, changes
    await engine.dispose()


def test_a_lesson_is_one_trimmed_line() -> None:
    assert check_lesson("  Check the\n card.  ") == "Check the card."


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("", "empty"),
        ("x" * 301, "longer than 300"),
        ("Account acc_000201 is fine.", "acc_000201"),
        ("The card card_fp_8f2a was used twice.", "card_fp_8f2a"),
        ("Logins from 203.0.113.9 are a proxy.", "203.0.113.9"),
    ],
)
def test_code_refuses_a_lesson_about_one_case(text: str, reason: str) -> None:
    with pytest.raises(LessonRefused, match=reason):
        check_lesson(text)


def test_a_lesson_may_not_copy_text_from_its_case() -> None:
    with pytest.raises(LessonRefused, match="Blip Gobsmackle"):
        check_lesson("Customers like blip gobsmackle travel a lot.", ["Blip Gobsmackle"])
    assert check_lesson("Customers travel a lot.", ["Blip Gobsmackle", "GB"])


async def test_every_change_is_a_new_version_and_any_version_can_be_restored(
    stores: tuple[PlaybookStore, ChangeLog],
) -> None:
    playbooks, _ = stores
    empty = await playbooks.current("R4")
    assert (empty.version, empty.lessons) == (0, [])

    first = await playbooks.add("R4", LESSON, at=T0)
    second = await playbooks.add("R4", "Look at the amounts too.", at=T0 + timedelta(seconds=1))
    await playbooks.edit("R4", first.lesson_id, enabled=False, at=T0 + timedelta(seconds=2))
    await playbooks.reorder("R4", [second.lesson_id, first.lesson_id], at=T0 + timedelta(seconds=3))
    await playbooks.delete("R4", second.lesson_id, at=T0 + timedelta(seconds=4))

    now = await playbooks.current("R4")
    assert now.version == 5
    assert [(lesson.text, lesson.enabled) for lesson in now.lessons] == [(LESSON, False)]
    assert [v.version for v in await playbooks.versions("R4")] == [5, 4, 3, 2, 1]

    restored = await playbooks.restore("R4", 2, at=T0 + timedelta(seconds=5))
    assert restored.version == 6
    assert [lesson.text for lesson in restored.lessons] == [LESSON, "Look at the amounts too."]
    assert restored.note == "restored version 2"


async def test_every_change_is_logged_with_what_it_was_before(
    stores: tuple[PlaybookStore, ChangeLog],
) -> None:
    playbooks, changes = stores
    lesson = await playbooks.add("general", LESSON, at=T0)
    await playbooks.edit("general", lesson.lesson_id, text="Shorter.", at=T0)

    [edited, added] = await changes.recent()
    assert (added.area, added.target, added.after) == ("playbook", "general", LESSON)
    assert edited.summary == "General version 2: edited a lesson"
    assert (edited.before["text"], edited.after["text"]) == (LESSON, "Shorter.")


async def test_a_playbook_stays_under_its_size_limit(
    stores: tuple[PlaybookStore, ChangeLog],
) -> None:
    playbooks, _ = stores
    playbooks.max_tokens = 100
    first = await playbooks.add("R1", "a" * 280, at=T0)  # about 72 tokens
    with pytest.raises(PlaybookFull, match="over its limit of 100"):
        await playbooks.add("R1", "b" * 200, at=T0)

    await playbooks.edit("R1", first.lesson_id, enabled=False, at=T0)
    await playbooks.add("R1", "b" * 200, at=T0)  # fits once the first is off
    assert (await playbooks.current("R1")).tokens == 52


async def test_unknown_playbooks_and_lessons_are_refused(
    stores: tuple[PlaybookStore, ChangeLog],
) -> None:
    playbooks, _ = stores
    with pytest.raises(UnknownPlaybook):
        await playbooks.add("R9", LESSON, at=T0)
    with pytest.raises(UnknownLesson):
        await playbooks.delete("R1", "lesson_nope", at=T0)
    with pytest.raises(UnknownPlaybook):
        await playbooks.restore("R1", 3, at=T0)


async def test_the_prompt_gets_the_rules_playbook_and_the_general_one_with_versions(
    stores: tuple[PlaybookStore, ChangeLog],
) -> None:
    playbooks, _ = stores
    assert await playbooks.prompt_section("R4") == ("", {"R4": 0, "general": 0})

    await playbooks.add("R4", LESSON, at=T0)
    off = await playbooks.add("R4", "Switched off.", at=T0)
    await playbooks.edit("R4", off.lesson_id, enabled=False, at=T0)
    await playbooks.add("general", "Weigh the innocent explanation first.", at=T0)
    await playbooks.add("R1", "Not for card testing.", at=T0)

    text, used = await playbooks.prompt_section("R4")
    assert used == {"R4": 3, "general": 1}
    assert f"R4 card testing playbook (version 3):\n- {LESSON}" in text
    assert "General playbook (version 1):\n- Weigh the innocent explanation first." in text
    assert "Switched off." not in text and "Not for card testing." not in text
