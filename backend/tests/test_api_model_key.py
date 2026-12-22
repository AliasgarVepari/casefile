"""`PUT` and `DELETE /api/model-key/{visitor}`: a visitor lends the site their own model key
(owner's decision, 13 Dec 2026). With no key the site is in recorded mode; while a visitor with
a key is connected, scenarios are generated and investigated live with it."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agent.llm.fake import ScriptedLLM
from app.api.stream import personal_status
from app.cases.visitor_keys import VisitorKeys
from app.main import create_app
from tests.agent_support import honest
from tests.test_api_cases import case_for, inject, runtime_of, wait_for
from tests.test_runtime import fast_settings
from tests.test_visitor_keys import KEY, Models, one

VISITOR = "0b9c2d0e-visitor-1"
URL = f"/api/model-key/{VISITOR}"


def app(
    tmp_path: Path,
    models: Models | None = None,
    *,
    providers: dict[str, Any] | None = None,
    **overrides: Any,
) -> TestClient:
    settings = fast_settings(tmp_path, inject_interval_per_ip_s=0, **overrides)
    return TestClient(create_app(settings, visitor_models=providers or one(models or Models())))


def keys_of(c: TestClient) -> VisitorKeys:
    return c.app.state.visitor_keys  # type: ignore[attr-defined,no-any-return]


def connected(c: TestClient, visitor: str = VISITOR) -> None:
    """What opening `/api/stream?visitor=...` does (a test cannot hold a stream open)."""
    keys_of(c).connect(visitor)


def world(c: TestClient) -> dict[str, Any]:
    return c.get("/api/health").json()["world"]  # type: ignore[no-any-return]


def test_a_key_needs_an_open_page(tmp_path: Path) -> None:
    with app(tmp_path) as c:
        response = c.put(URL, json={"key": KEY})

    assert response.status_code == 409
    assert KEY not in response.text


def test_a_lent_key_makes_the_site_live_and_deleting_it_ends_that(tmp_path: Path) -> None:
    with app(tmp_path) as c:
        before = world(c)
        connected(c)
        lent = c.put(URL, json={"key": KEY})
        during = world(c)
        mine = personal_status(runtime_of(c).status, keys_of(c), VISITOR)()
        deleted = c.delete(URL)
        after = world(c)

    assert before["agent"] == "off" and before["visitor_keys"] == 0
    assert lent.status_code == 200
    assert lent.json() == {
        "active": True,
        "provider": "Gemini",
        "model": "scripted-model",
        "left": 50,
        "note": None,
    }
    assert during["agent"] == "scripted" and during["agent_note"] is None
    assert during["visitor_keys"] == 1 and during["on_visitor_key"] is True
    assert during["visitor_keys_allowed"] is True and during["visitor_key_investigations"] == 50
    # Only the visitor's own stream says anything about their key.
    assert during["your_key"] is None
    assert mine.your_key is not None and mine.your_key.active  # type: ignore[attr-defined]
    assert deleted.status_code == 204
    assert after["agent"] == "off" and after["visitor_keys"] == 0
    for response in (lent, deleted):
        assert KEY not in response.text
    assert KEY not in str(during) and KEY not in mine.model_dump_json()


@pytest.mark.parametrize("bad", ["short", "has spaces in it 00000000000", "x" * 301])
def test_a_key_of_the_wrong_shape_is_refused_without_repeating_it(tmp_path: Path, bad: str) -> None:
    with app(tmp_path) as c:
        connected(c)
        response = c.put(URL, json={"key": bad})

    assert response.status_code == 400
    assert bad not in response.text


def test_a_key_the_provider_rejects_is_refused(tmp_path: Path) -> None:
    with app(tmp_path, Models(rejects=frozenset({KEY}))) as c:
        connected(c)
        response = c.put(URL, json={"key": KEY})
        status = world(c)

    assert response.status_code == 400
    assert response.json()["detail"] == "Gemini does not accept that key"
    assert KEY not in response.text
    assert status["visitor_keys"] == 0


def test_a_request_that_is_not_a_key_at_all_is_refused_without_repeating_it(tmp_path: Path) -> None:
    with app(tmp_path) as c:
        connected(c)
        responses = [
            c.put(URL, json={"key": {"nested": KEY}}),
            c.put(URL, json={"wrong": KEY}),
            c.put("/api/model-key/no", json={"key": KEY}),
        ]

    assert [r.status_code for r in responses] == [422, 422, 404]
    assert all(KEY not in r.text for r in responses)


def test_keys_cannot_be_tried_quickly(tmp_path: Path) -> None:
    with app(tmp_path, key_attempt_interval_s=5) as c:
        connected(c)
        first = c.put(URL, json={"key": "short"})
        second = c.put(URL, json={"key": KEY})

    assert (first.status_code, second.status_code) == (400, 429)
    assert int(second.headers["retry-after"]) > 0


def test_the_site_can_refuse_visitors_keys_altogether(tmp_path: Path) -> None:
    settings = fast_settings(tmp_path, visitor_keys_enabled=False)
    with TestClient(create_app(settings)) as c:
        keys_of(c).connect(VISITOR)
        response = c.put(URL, json={"key": KEY})
        status = world(c)

    assert response.status_code == 503
    assert status["visitor_keys_allowed"] is False


def test_with_a_visitors_key_an_injected_scenario_is_generated_and_investigated_live(
    tmp_path: Path, recordings: tuple[Path, Path]
) -> None:
    models = Models(client=ScriptedLLM(honest))
    with app(
        tmp_path,
        models,
        replay_enabled=True,
        recorded_scenarios_dir=recordings[0],
        recorded_investigations_dir=recordings[1],
    ) as c:
        before = world(c)
        connected(c)
        assert c.put(URL, json={"key": KEY}).status_code == 200
        run = inject(c, "F1")
        script = runtime_of(c).director.active[-1]
        case = wait_for(lambda: case_for(c, run, "awaiting_review"), seconds=60)
        left = keys_of(c).state(VISITOR)

    assert before["agent"] == "recorded"
    assert script.recording is None
    assert case["mode"] == "scripted"  # the fake's mode; "live" with the real client
    assert case["report"]["typology"] == "low_trade_cashout"
    # The whole site is live on the key: background flags used it too.
    assert left is not None and left.left is not None and left.left < 50
    assert models.made == [KEY]


def test_when_the_visitor_leaves_the_site_goes_back_to_recorded_runs(
    tmp_path: Path, recordings: tuple[Path, Path]
) -> None:
    with app(
        tmp_path,
        replay_enabled=True,
        recorded_scenarios_dir=recordings[0],
        recorded_investigations_dir=recordings[1],
    ) as c:
        connected(c)
        c.put(URL, json={"key": KEY})
        live = world(c)["agent"]
        keys_of(c).disconnect(VISITOR)
        after = world(c)
        run = inject(c, "F1")
        case = wait_for(lambda: case_for(c, run, "awaiting_review"), seconds=60)

    assert live == "scripted"
    assert after["agent"] == "recorded" and after["visitor_keys"] == 0
    assert case["mode"] == "recorded"


def test_the_key_goes_to_the_provider_the_visitor_names(tmp_path: Path) -> None:
    # Owner's request (14 Dec 2026): Gemini, OpenAI, Anthropic and DeepSeek keys are taken.
    gemini = Models()
    claude = Models(label="Anthropic", model="claude-scripted")
    with app(tmp_path, providers={"gemini": gemini, "anthropic": claude}) as c:
        offered = world(c)["visitor_key_providers"]
        connected(c)
        lent = c.put(URL, json={"key": KEY, "provider": "anthropic"})

    assert offered == [
        {"id": "gemini", "label": "Gemini", "model": "scripted-model"},
        {"id": "anthropic", "label": "Anthropic", "model": "claude-scripted"},
    ]
    assert lent.status_code == 200
    assert (lent.json()["provider"], lent.json()["model"]) == ("Anthropic", "scripted-model")
    assert (gemini.checked, claude.checked, claude.made) == ([], [KEY], [KEY])


@pytest.mark.parametrize(
    ("provider", "status"),
    [("mistral", 400), (7, 422), (["anthropic"], 422)],
)
def test_a_provider_the_site_does_not_take_is_refused_without_repeating_the_key(
    tmp_path: Path, provider: Any, status: int
) -> None:
    models = Models()
    with app(tmp_path, models) as c:
        connected(c)
        response = c.put(URL, json={"key": KEY, "provider": provider})

    assert response.status_code == status
    assert KEY not in response.text
    assert models.checked == []


def test_the_site_takes_keys_for_the_four_major_providers(tmp_path: Path) -> None:
    from app.runtime import visitor_models

    settings = fast_settings(tmp_path, deepseek_model="deepseek-v4-pro")
    models = visitor_models(settings)
    off = visitor_models(fast_settings(tmp_path, visitor_keys_enabled=False))

    assert models is not None and off is None
    # Gemini first: it is what a visitor who names no provider gets, and the one measured.
    assert [(name, m.label, m.model) for name, m in models.items()] == [
        ("gemini", "Gemini", settings.llm_model),
        ("openai", "OpenAI", "gpt-6.2-sol"),
        ("anthropic", "Anthropic", "claude-opus-5-5"),
        ("deepseek", "DeepSeek", "deepseek-v4-pro"),
    ]
    # Each model is priced at its own rates on the scorecard, under the name in the settings.
    assert settings.model_prices == {
        "gpt-6.2-sol": (2.0, 10.0),
        "claude-opus-5-5": (4.0, 20.0),
        "deepseek-v4-pro": (0.3, 1.2),
    }
    # A key's client is behind the site's own per-minute cap and names its model.
    client = models["deepseek"].client(KEY)
    assert (client.model, client.mode) == ("deepseek-v4-pro", "live")
    assert hasattr(client, "max_wait_s")


def test_a_round_of_proposals_runs_on_a_visitor_s_key(tmp_path: Path) -> None:
    """The public site has no key of its own. A visitor who lends theirs (from the console's
    own quiet stream, say) pays for a round of rule proposals too."""
    from tests.test_console_rules import THRESHOLD, everyone

    models = Models(client=ScriptedLLM(everyone(THRESHOLD)))
    with app(tmp_path, models) as c:
        connected(c)
        assert c.put(URL, json={"key": KEY}).status_code == 200
        assert c.post("/api/console/proposals/run").status_code == 202
        done = wait_for(lambda: next(iter(c.get("/api/console/proposals").json()), None))

    assert done["status"] != "failed", done.get("problem")
    assert models.made == [KEY]
