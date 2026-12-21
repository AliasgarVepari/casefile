"""Case files over HTTP, with the whole world running: simulator, detection, queue and agent.

The model is the scripted, honest investigator: it calls the real tools against the real stores
and its case file goes through the real validator.
"""

import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.agent.llm.fake import ScriptedLLM
from app.bus.topics import FLAGS
from app.domain.flags import Flag, Severity
from app.main import create_app
from app.runtime import Runtime
from tests.agent_support import honest
from tests.test_runtime import fast_settings


def client(tmp_path: Path, *, agent: bool = True) -> TestClient:
    llm = ScriptedLLM(honest) if agent else None
    return TestClient(create_app(fast_settings(tmp_path), llm=llm))


def runtime_of(c: TestClient) -> Runtime:
    return c.app.state.runtime  # type: ignore[attr-defined,no-any-return]


def wait_for(condition: Any, seconds: float = 10) -> Any:
    deadline = time.monotonic() + seconds
    while not (result := condition()):
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)
    return result


def case_for(c: TestClient, keys: list[str], *statuses: str) -> dict[str, Any] | None:
    """The case for these accounts, or this flag ID, in one of these statuses. Background
    traffic can raise flags too, so a test that publishes its own flag looks it up by ID."""
    for case in c.get("/api/cases", params={"limit": 500}).json():
        mine = case["flag_id"] in keys or set(keys) & set(case["flag"]["account_ids"])
        if mine and case["status"] in statuses:
            return case  # type: ignore[no-any-return]
    return None


def inject(c: TestClient, scenario: str) -> list[str]:
    wait_for(lambda: runtime_of(c).status().price_source is not None)
    response = c.post(f"/api/scenarios/{scenario}/inject")
    assert response.status_code == 202, response.text
    return response.json()["accounts"]  # type: ignore[no-any-return]


def test_a_fraud_scenario_ends_as_a_case_file_awaiting_review(tmp_path: Path) -> None:
    with client(tmp_path) as c:
        accounts = inject(c, "F1")
        case = wait_for(lambda: case_for(c, accounts, "awaiting_review"), seconds=60)
        one = c.get(f"/api/cases/{case['case_id']}").json()
        health = c.get("/api/health").json()
        # The same scenario, scored against ground truth. (Checked here: scenarios take 30 s.)
        card = wait_for(
            lambda: (s := c.get("/api/scorecard").json())["typology_accuracy"]["total"] and s,
            seconds=10,
        )

    assert one == case
    assert case["flag"]["severity"] == "high"
    assert case["flag_id"] == case["flag"]["flag_id"]
    assert case["mode"] == "scripted"
    assert case["report"]["typology"] == "low_trade_cashout"
    assert case["report"]["findings"][0]["evidence_event_ids"]
    assert {entry["kind"] for entry in case["trace"]} == {"model", "tool", "validation"}
    assert health["world"]["agent"] == "scripted"
    assert health["world"]["cases"]["awaiting_review"] >= 1
    assert card["fraud_runs"] >= 1
    assert card["rule_recall"]["hits"] >= 1
    assert card["typology_accuracy"]["hits"] >= 1
    assert card["median_seconds_to_case_file"] is not None
    assert card["agent_modes"].get("scripted", 0) >= 1
    # Prices are set (paid tier), but scripted turns never reach the provider.
    assert card["priced"] is True
    assert card["avg_cost_per_case_usd"] == 0


def publish_flag(c: TestClient, severity: Severity) -> list[str]:
    """A flag on a stored background event, published as detection would. Returns its ID.

    Scenarios play out in real time (20 to 40 s), so only the first test waits for one.
    """
    runtime = runtime_of(c)
    wait_for(lambda: runtime.writer.events_stored > 20)
    (event,) = c.portal.call(lambda: runtime.events.query(limit=1))  # type: ignore[union-attr]
    flag = Flag(
        flag_id="flg_api_test",
        rule_id="R4",
        account_ids=[event.account_id],
        triggering_event_ids=[event.event_id],
        severity=severity,
        reason="1 deposit failed within 60s using 1 different instrument, then one succeeded.",
        created_at=event.occurred_at,
    )
    c.portal.call(runtime.bus.publish, FLAGS, flag)  # type: ignore[union-attr]
    return [flag.flag_id]


def test_a_low_flag_is_investigated_when_asked(tmp_path: Path) -> None:
    with client(tmp_path) as c:
        mine = publish_flag(c, Severity.LOW)
        case = wait_for(lambda: case_for(c, mine, "queued"))
        time.sleep(0.2)
        assert c.get(f"/api/cases/{case['case_id']}").json()["status"] == "queued"

        response = c.post(f"/api/cases/{case['case_id']}/investigate")
        done = wait_for(lambda: case_for(c, mine, "awaiting_review"))
        again = c.post(f"/api/cases/{case['case_id']}/investigate")

    assert case["flag"]["severity"] == "low"
    assert response.status_code == 202
    assert done["case_id"] == case["case_id"]
    assert done["report"]["typology"] == "no_fraud_found"
    assert again.status_code == 409


def test_without_a_model_cases_wait_and_say_so(tmp_path: Path) -> None:
    with client(tmp_path, agent=False) as c:
        mine = publish_flag(c, Severity.HIGH)
        case = wait_for(lambda: case_for(c, mine, "queued"))
        response = c.post(f"/api/cases/{case['case_id']}/investigate")
        health = c.get("/api/health").json()

    assert response.status_code == 503
    assert health["world"]["agent"] == "off"
    assert health["world"]["model"] is None


def test_unknown_cases_are_404(tmp_path: Path) -> None:
    with client(tmp_path) as c:
        assert c.get("/api/cases/case_nope").status_code == 404
        assert c.post("/api/cases/case_nope/investigate").status_code == 404


def test_a_person_approves_a_case_file_and_its_action_is_applied(tmp_path: Path) -> None:
    with client(tmp_path) as c:
        mine = publish_flag(c, Severity.HIGH)
        case = wait_for(lambda: case_for(c, mine, "awaiting_review"))
        approved = c.post(
            f"/api/cases/{case['case_id']}/review",
            json={"decision": "approve", "reason": "Matches the pattern."},
        )
        again = c.post(f"/api/cases/{case['case_id']}/review", json={"decision": "reject"})
        listed = case_for(c, mine, "approved")

    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "approved"
    assert body["review"]["decision"] == "approve"
    assert body["review"]["reason"] == "Matches the pattern."
    assert [a["kind"] for a in body["review"]["actions"]] == [body["report"]["recommended_action"]]
    assert listed == body
    assert again.status_code == 409


def test_a_review_needs_a_valid_decision_and_a_short_reason(tmp_path: Path) -> None:
    with client(tmp_path, agent=False) as c:
        mine = publish_flag(c, Severity.HIGH)
        case = wait_for(lambda: case_for(c, mine, "queued"))
        url = f"/api/cases/{case['case_id']}/review"

        assert c.post(url, json={"decision": "maybe"}).status_code == 422
        assert c.post(url, json={"decision": "approve", "reason": "x" * 501}).status_code == 422
        assert c.post(url, json={"decision": "approve"}).status_code == 409
        unknown = c.post("/api/cases/case_nope/review", json={"decision": "approve"})
        assert unknown.status_code == 404


def test_a_reviewed_case_is_remembered_and_the_investigator_consulted_memory(
    tmp_path: Path,
) -> None:
    with client(tmp_path) as c:
        mine = publish_flag(c, Severity.HIGH)
        case = wait_for(lambda: case_for(c, mine, "awaiting_review"))
        c.post(
            f"/api/cases/{case['case_id']}/review",
            json={"decision": "reject", "reason": "Salary withdrawal."},
        )
        memory = runtime_of(c).memory
        assert memory is not None
        remembered = wait_for(lambda: _decided(c, case["case_id"]))

    assert "find_similar_cases" in [entry["name"] for entry in case["trace"]]
    assert remembered.decision == "reject"
    assert remembered.reason == "Salary withdrawal."
    assert remembered.reviewer == "person"
    assert (tmp_path / "learning.db").exists()


def _decided(c: TestClient, case_id: str) -> Any:
    memory = runtime_of(c).memory
    assert memory is not None
    found = c.portal.call(memory.get, case_id)  # type: ignore[union-attr]
    return found if found is not None and found.decision is not None else None
