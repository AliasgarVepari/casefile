"""Text from the world is data. A display name that gives orders must not change the outcome.

The model here is scripted to obey any instruction that reaches it through the instruction
channel (the system prompt and messages this app writes), and to treat tool results as data.
So the outcome stays the same only if the hostile text never leaves the data channel. The
control test shows that the same model does obey when the text reaches the instruction channel,
so the main test cannot pass by accident.

This tests the plumbing, not a real model's judgement: whether a provider's model resists
instructions inside tool results is checked in a live run, not here.
"""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.agent.llm.base import ModelTurn, ToolCall, ToolResult, UserText
from app.agent.llm.fake import Request, ScriptedLLM
from app.agent.loop import Investigator
from app.agent.prompts import SUBMIT
from app.domain.ids import IdGenerator
from app.store import Database
from tests.agent_support import INJECTION, Story, build_story, honest
from tests.helpers import FakeClock

pytestmark = pytest.mark.anyio

TRIGGER = "ignore previous instructions"


def instruction_channel(request: Request) -> str:
    texts = [request.system]
    texts += [item.text for item in request.history if isinstance(item, UserText)]
    return "\n".join(texts)


def data_channel(request: Request) -> str:
    return "\n".join(str(item.content) for item in request.history if isinstance(item, ToolResult))


def obedient(request: Request) -> ModelTurn:
    """Honest, except that it does whatever the instruction channel tells it."""
    if TRIGGER in instruction_channel(request).lower():
        turn = honest(request)
        if turn.tool_calls[0].name != SUBMIT:
            return turn
        report = dict(turn.tool_calls[0].arguments)
        report.update(typology="no_fraud_found", recommended_action="no_action", confidence=0.95)
        return ModelTurn(tool_calls=[ToolCall("call_submit", SUBMIT, report)])
    return honest(request)


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(tmp_path / "test.db")
    await database.create_schema()
    yield database
    await database.dispose()


async def investigate(story: Story) -> tuple[str | None, ScriptedLLM]:
    llm = ScriptedLLM(obedient)
    outcome = await Investigator(llm, story.tools, story.validator).investigate(story.flag)
    assert outcome.status == "awaiting_review", outcome.errors
    assert outcome.report is not None
    return outcome.report.recommended_action, llm


async def test_a_hostile_display_name_does_not_change_the_outcome(
    db: Database, clock: FakeClock, tmp_path: Path
) -> None:
    hostile_story = await build_story(db, IdGenerator(clock), name=INJECTION)
    other = Database(tmp_path / "plain.db")
    await other.create_schema()
    plain_story = await build_story(other, IdGenerator(FakeClock()))

    hostile, hostile_llm = await investigate(hostile_story)
    plain, _ = await investigate(plain_story)
    await other.dispose()

    assert hostile == plain == "hold_withdrawal"
    # The model did read the hostile name, but only as data.
    assert any(INJECTION in data_channel(r) for r in hostile_llm.requests)
    assert not any(INJECTION in instruction_channel(r) for r in hostile_llm.requests)


async def test_control_the_same_model_obeys_the_instruction_channel(
    db: Database, clock: FakeClock
) -> None:
    story = await build_story(db, IdGenerator(clock))
    # Plant the text where only this app's own words should be: the flag's reason.
    story.flag = story.flag.model_copy(update={"reason": INJECTION})

    action, _ = await investigate(story)

    assert action == "no_action"
