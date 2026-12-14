"""A visitor can lend the site their own model key (owner's decision, 13 Dec 2026). While their
page is connected, new flags are investigated live with it; with no such key the site stays in
recorded mode. The key lives in memory only and never appears in anything the site shows."""

from typing import Any

import pytest

from app.agent.llm.base import Item, KeyRejected, LLMError, ModelTurn, RateLimited, ToolSpec
from app.agent.llm.fake import ScriptedLLM
from app.cases.agents import Agents, DailyBudget
from app.cases.visitor_keys import BadKey, NotConnected, TooManyKeys, VisitorKeys
from app.domain.flags import Severity
from tests.helpers import FakeClock
from tests.test_agents import flag, investigator, replaying

KEY = "AIzaSyD-visitor-key-0000000000000000001"
OTHER = "AIzaSyD-visitor-key-0000000000000000002"

pytestmark = pytest.mark.anyio


class Failing:
    """A model client whose every request fails the same way."""

    model = "scripted-model"
    mode = "scripted"

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        raise self.error


class Models:
    """Stands in for a provider: hands out a client per key and says which keys are good."""

    def __init__(
        self,
        *,
        rejects: frozenset[str] = frozenset(),
        client: Any = None,
        label: str = "Gemini",
        model: str = "scripted-model",
    ) -> None:
        self.label = label
        self.model = model
        self.rejects = rejects
        self.made: list[str] = []
        self.checked: list[str] = []
        self._client = client

    def client(self, key: str) -> Any:
        self.made.append(key)
        return self._client or ScriptedLLM([])

    async def check(self, key: str) -> None:
        self.checked.append(key)
        if key in self.rejects:
            raise KeyRejected("API key not valid")


def one(models: Models) -> dict[str, Any]:
    """The site with a single provider, the one a visitor gets without naming any."""
    return {"gemini": models}


async def lent(keys: VisitorKeys, visitor: str = "v1", key: str = KEY) -> None:
    keys.connect(visitor)
    await keys.add(visitor, key)


async def test_a_key_is_used_only_while_its_visitor_is_connected() -> None:
    keys = VisitorKeys(one(Models()))
    assert not keys.ready() and keys.take() is None

    await lent(keys)

    assert keys.ready() and keys.count == 1
    assert keys.take() is not None
    keys.disconnect("v1")
    assert not keys.ready() and keys.take() is None and keys.count == 0
    assert keys.state("v1") is None


async def test_a_key_needs_a_connected_page() -> None:
    keys = VisitorKeys(one(Models()))

    with pytest.raises(NotConnected):
        await keys.add("nobody", KEY)


async def test_a_visitor_with_two_tabs_keeps_the_key_until_the_last_one_closes() -> None:
    keys = VisitorKeys(one(Models()))
    keys.connect("v1")
    await lent(keys)

    keys.disconnect("v1")
    assert keys.ready()
    keys.disconnect("v1")
    assert not keys.ready()


async def test_the_visitor_can_delete_their_key() -> None:
    keys = VisitorKeys(one(Models()))
    await lent(keys)

    keys.remove("v1")

    assert not keys.ready()
    assert keys.state("v1") is None


@pytest.mark.parametrize("bad", ["", "short", "has spaces in it 00000000000", "x" * 301, "é" * 30])
async def test_a_key_of_the_wrong_shape_is_refused_without_asking_the_provider(bad: str) -> None:
    models = Models()
    keys = VisitorKeys(one(models))
    keys.connect("v1")

    with pytest.raises(BadKey):
        await keys.add("v1", bad)

    assert models.checked == [] and not keys.ready()


async def test_a_key_the_provider_rejects_is_not_kept() -> None:
    keys = VisitorKeys(one(Models(rejects=frozenset({KEY}))))
    keys.connect("v1")

    with pytest.raises(BadKey) as refused:
        await keys.add("v1", KEY)

    assert KEY not in str(refused.value)
    assert not keys.ready()


async def test_only_so_many_keys_are_held_at_once() -> None:
    keys = VisitorKeys(one(Models()), most=1)
    await lent(keys, "v1", KEY)
    keys.connect("v2")

    with pytest.raises(TooManyKeys):
        await keys.add("v2", OTHER)

    # Replacing your own key is not one more key.
    await keys.add("v1", OTHER)
    assert keys.count == 1


async def test_a_key_pays_for_a_limited_number_of_investigations() -> None:
    keys = VisitorKeys(one(Models()), investigations=2)
    await lent(keys)

    state = keys.state("v1")
    assert state is not None and state.active and state.left == 2
    assert keys.take() is not None
    assert keys.state("v1").left == 1  # type: ignore[union-attr]
    assert keys.take() is not None

    assert keys.take() is None and not keys.ready()
    state = keys.state("v1")
    assert state is not None and not state.active
    assert "2 investigations" in (state.note or "")


async def test_connected_keys_take_turns() -> None:
    models = Models()
    keys = VisitorKeys(one(models))
    await lent(keys, "v1", KEY)
    await lent(keys, "v2", OTHER)

    for _ in range(4):
        assert keys.take() is not None

    assert keys.state("v1").left == keys.state("v2").left  # type: ignore[union-attr]


async def test_a_key_the_provider_rejects_mid_run_is_dropped_and_its_owner_told() -> None:
    error = KeyRejected(f"API key not valid: {KEY}")
    keys = VisitorKeys(one(Models(client=Failing(error))))
    await lent(keys)
    llm = keys.take()
    assert llm is not None

    with pytest.raises(KeyRejected) as raised:
        await llm.next_turn("system", [], [])

    assert KEY not in str(raised.value)
    assert not keys.ready()
    state = keys.state("v1")
    assert state is not None and not state.active and "rejected" in (state.note or "")


async def test_a_quota_refusal_pauses_that_key_only() -> None:
    clock = FakeClock()
    keys = VisitorKeys(one(Models(client=Failing(RateLimited("429")))), pause_s=600, clock=clock)
    await lent(keys)
    llm = keys.take()
    assert llm is not None

    with pytest.raises(RateLimited):
        await llm.next_turn("system", [], [])

    assert not keys.ready()
    state = keys.state("v1")
    assert state is not None and state.active and "paused" in (state.note or "")
    clock.advance(601)
    assert keys.ready() and keys.state("v1").note is None  # type: ignore[union-attr]


async def test_the_key_never_appears_in_an_error_the_site_shows() -> None:
    keys = VisitorKeys(one(Models(client=Failing(LLMError(f"request with key={KEY} failed")))))
    await lent(keys)
    llm = keys.take()
    assert llm is not None

    with pytest.raises(LLMError) as raised:
        await llm.next_turn("system", [], [])

    assert KEY not in str(raised.value) and "failed" in str(raised.value)
    assert raised.value.__cause__ is None and raised.value.__suppress_context__
    assert KEY not in repr(keys) and KEY not in repr(keys.state("v1"))


# --- with the chooser -----------------------------------------------------------------------


def agents_with(keys: VisitorKeys, live: Any = None, replay: Any = None) -> Agents:
    return Agents(live, replay, DailyBudget(5), visitors=keys, lend=investigator)


async def test_with_no_key_the_site_is_in_recorded_mode_and_a_key_makes_it_live() -> None:
    keys = VisitorKeys(one(Models()))
    agents = agents_with(keys, replay=replaying())
    assert agents.mode == "recorded"
    assert agents.why_not_live() == "no model key is configured"

    await lent(keys)

    assert agents.mode == "scripted"  # the fake's own mode; "live" with the real client
    assert agents.live_ready() and agents.why_not_live() is None
    assert agents.can_investigate(flag())
    chosen = agents.choose(flag())
    assert chosen is not None and chosen.llm.mode == "scripted"
    assert keys.state("v1").left == 49  # type: ignore[union-attr]

    keys.remove("v1")
    assert agents.mode == "recorded" and agents.choose(flag()) is None


async def test_a_visitors_key_is_used_before_the_sites_own() -> None:
    keys = VisitorKeys(one(Models()))
    budget = DailyBudget(5)
    own = investigator(ScriptedLLM([]))
    agents = Agents(own, None, budget, visitors=keys, lend=investigator)
    await lent(keys)

    chosen = agents.choose(flag())

    assert chosen is not own and budget.used == 0
    keys.remove("v1")
    assert agents.choose(flag()) is own and budget.used == 1


async def test_a_recorded_flag_is_still_replayed_and_costs_the_visitor_nothing() -> None:
    keys = VisitorKeys(one(Models()))
    recorded = flag(reason="A recorded run.")
    replay = replaying(recorded)
    agents = agents_with(keys, replay=replay)
    await lent(keys)

    assert agents.choose(recorded) is replay
    assert keys.state("v1").left == 50  # type: ignore[union-attr]


async def test_a_visitors_key_does_not_pay_for_low_flags_nobody_asked_about() -> None:
    keys = VisitorKeys(one(Models()))
    agents = agents_with(keys)
    await lent(keys)

    assert agents.automatic(flag(Severity.HIGH)) and agents.automatic(flag(Severity.MEDIUM))
    assert not agents.automatic(flag(Severity.LOW))
    # A visitor who opens the low case still gets it investigated.
    assert agents.can_investigate(flag(Severity.LOW))


async def test_a_key_is_checked_and_used_with_the_provider_it_is_for() -> None:
    # Owner's request (14 Dec 2026): Gemini, OpenAI, Anthropic and DeepSeek keys are taken.
    gemini = Models()
    claude = Models(label="Anthropic", model="claude-opus-5-5", client=Failing(LLMError("x")))
    keys = VisitorKeys({"gemini": gemini, "anthropic": claude})
    keys.connect("v1")

    state = await keys.add("v1", KEY, "anthropic")

    assert [(p.id, p.label, p.model) for p in keys.providers] == [
        ("gemini", "Gemini", "scripted-model"),
        ("anthropic", "Anthropic", "claude-opus-5-5"),
    ]
    assert (gemini.checked, claude.checked, claude.made) == ([], [KEY], [KEY])
    assert (state.provider, state.model) == ("Anthropic", "scripted-model")
    assert keys.model == "scripted-model"


async def test_a_visitor_who_names_no_provider_gets_the_first() -> None:
    gemini, claude = Models(), Models(label="Anthropic")
    keys = VisitorKeys({"gemini": gemini, "anthropic": claude})
    keys.connect("v1")

    await keys.add("v1", KEY)

    assert (gemini.checked, claude.checked) == ([KEY], [])


async def test_a_provider_the_site_does_not_take_is_refused_before_anyone_is_asked() -> None:
    models = Models()
    keys = VisitorKeys(one(models))
    keys.connect("v1")

    with pytest.raises(BadKey, match="does not take keys for that provider"):
        await keys.add("v1", KEY, "mistral")

    assert models.checked == [] and keys.count == 0


async def test_what_a_visitor_is_told_names_their_provider() -> None:
    clock = FakeClock()
    refusing = Models(label="DeepSeek", client=Failing(RateLimited("429")))
    keys = VisitorKeys({"deepseek": refusing}, clock=clock)
    keys.connect("v1")
    await keys.add("v1", KEY, "deepseek")
    client = keys.take()
    assert client is not None

    with pytest.raises(RateLimited):
        await client.next_turn("s", [], [])
    paused = keys.state("v1")
    rejecting = VisitorKeys({"deepseek": Models(label="DeepSeek", rejects=frozenset({KEY}))})
    rejecting.connect("v1")
    with pytest.raises(BadKey, match="^DeepSeek does not accept that key$"):
        await rejecting.add("v1", KEY)

    assert paused is not None
    assert paused.note == "DeepSeek refused your key for quota or billing; it is paused"
