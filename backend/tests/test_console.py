"""The console (docs/design.md, sections 6 and 8): settings applied live, the playbook library,
the lesson queue, memory and the change log, through the API."""

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.agent.llm.base import ModelTurn
from app.agent.llm.fake import Request, ScriptedLLM, call
from app.bus.topics import FLAGS
from app.domain.flags import Flag, Severity
from app.learning.drafts import SYSTEM as DRAFT_SYSTEM
from app.main import create_app
from tests.agent_support import honest
from tests.test_api_cases import case_for, runtime_of, wait_for
from tests.test_runtime import fast_settings

LESSON = "Before calling card testing, check whether every failed attempt used the same card."


def drafting_too(request: Request) -> ModelTurn:
    """The honest investigator, and a drafter that reads the case and submits one lesson."""
    if request.system != DRAFT_SYSTEM:
        return honest(request)
    if not any(getattr(item, "name", None) == "get_case" for item in request.history):
        return call("get_case")
    return call("submit_lesson", playbook="R4", lesson=LESSON)


def app(tmp_path: Path, llm: ScriptedLLM | None = None, **overrides: Any) -> TestClient:
    settings = fast_settings(tmp_path, **overrides)
    return TestClient(create_app(settings, llm=llm or ScriptedLLM(drafting_too)))


def publish(c: TestClient, flag_id: str) -> list[str]:
    runtime = runtime_of(c)
    wait_for(lambda: runtime.writer.events_stored > 20)
    (event,) = c.portal.call(lambda: runtime.events.query(limit=1))  # type: ignore[union-attr]
    flag = Flag(
        flag_id=flag_id,
        rule_id="R4",
        account_ids=[event.account_id],
        triggering_event_ids=[event.event_id],
        severity=Severity.HIGH,
        reason="3 deposits failed within 60s using 1 different instrument, then one succeeded.",
        created_at=event.occurred_at,
    )
    c.portal.call(runtime.bus.publish, FLAGS, flag)  # type: ignore[union-attr]
    return [flag_id]


def test_a_rejection_produces_a_draft_and_the_approved_lesson_reaches_the_next_prompt(
    tmp_path: Path,
) -> None:
    llm = ScriptedLLM(drafting_too)
    with app(tmp_path, llm) as c:
        first = wait_for(lambda: case_for(c, publish(c, "flg_first"), "awaiting_review"))
        refused = c.post(f"/api/cases/{first['case_id']}/review", json={"decision": "reject"})
        rejected = c.post(
            f"/api/cases/{first['case_id']}/review",
            json={"decision": "reject", "reason": "One card tried three times: a fumbled card."},
        )
        assert rejected.status_code == 200

        draft = wait_for(lambda: c.get("/api/console/drafts", params={"status": "waiting"}).json())[
            0
        ]
        approved = c.post(f"/api/console/drafts/{draft['draft_id']}/approve", json={}).json()

        second = wait_for(lambda: case_for(c, publish(c, "flg_second"), "awaiting_review"))
        prompts = [r.system for r in llm.requests if r.system != DRAFT_SYSTEM]
        changes = c.get("/api/console/changes").json()

    assert refused.status_code == 422 and "reason" in refused.json()["detail"]
    assert draft["case_id"] == first["case_id"]
    assert draft["text"] == LESSON and draft["playbook"] == "R4"
    assert draft["case"]["review"]["reason"] == "One card tried three times: a fumbled card."
    assert draft["case"]["case_file"] == first["report"]
    assert draft["model"] == "scripted-model"
    assert approved["lesson"]["text"] == LESSON and approved["lesson"]["source"] == "draft"
    assert approved["draft"]["status"] == "approved"

    assert LESSON not in prompts[0]
    assert f"R4 card testing playbook (version 1):\n- {LESSON}" in prompts[-1]
    assert first["playbooks"] == {"R4": 0, "general": 0}
    assert second["playbooks"] == {"R4": 1, "general": 0}
    assert [change["area"] for change in changes[:2]] == ["draft", "playbook"]


def test_without_a_model_the_draft_waits_for_a_person_to_write_it(tmp_path: Path) -> None:
    with app(tmp_path, lesson_drafts_per_day=0) as c:
        case = wait_for(lambda: case_for(c, publish(c, "flg_one"), "awaiting_review"))
        c.post(
            f"/api/cases/{case['case_id']}/review",
            json={"decision": "reject", "reason": "Not card testing."},
        )
        draft = wait_for(lambda: c.get("/api/console/drafts").json())[0]
        empty = c.post(f"/api/console/drafts/{draft['draft_id']}/approve", json={})
        written = c.post(
            f"/api/console/drafts/{draft['draft_id']}/approve",
            json={"text": "Weigh a single card differently.", "playbook": "general"},
        )
        general = c.get("/api/console/playbooks/general").json()

    assert draft["status"] == "needs_writing" and draft["text"] is None
    assert "lesson drafts are used up" in draft["problem"]
    assert empty.status_code == 422
    assert written.status_code == 200
    assert written.json()["lesson"]["source"] == "person"
    assert [lesson["text"] for lesson in general["lessons"]] == ["Weigh a single card differently."]


def test_the_library_adds_edits_reorders_restores_and_refuses_case_text(tmp_path: Path) -> None:
    with app(tmp_path) as c:
        base = "/api/console/playbooks/R1"
        one = c.post(f"{base}/lessons", json={"text": "First lesson."}).json()
        two = c.post(f"{base}/lessons", json={"text": "Second lesson."}).json()
        bad = c.post(f"{base}/lessons", json={"text": "Watch acc_000201."})
        c.patch(f"{base}/lessons/{one['lesson_id']}", json={"enabled": False})
        c.put(f"{base}/order", json={"lesson_ids": [two["lesson_id"], one["lesson_id"]]})
        c.delete(f"{base}/lessons/{two['lesson_id']}")
        versions = c.get(f"{base}/versions").json()
        restored = c.post(f"{base}/restore", json={"version": 2}).json()
        missing = c.post("/api/console/playbooks/R9/lessons", json={"text": "x"})
        listed = c.get("/api/console/playbooks").json()

    assert bad.status_code == 422 and "acc_000201" in bad.json()["detail"]
    assert [v["version"] for v in versions] == [5, 4, 3, 2, 1]
    assert restored["version"] == 6
    assert [lesson["text"] for lesson in restored["lessons"]] == ["First lesson.", "Second lesson."]
    assert missing.status_code == 404
    assert [p["name"] for p in listed] == ["R1", "R2", "R3", "R4", "R5", "general"]


def test_a_setting_applies_to_the_running_world_and_is_logged(tmp_path: Path) -> None:
    with app(tmp_path) as c:
        runtime = runtime_of(c)
        listed = {s["name"]: s for s in c.get("/api/console/settings").json()}
        changed = c.put("/api/console/settings/detection.r4_min_failures", json={"value": 5}).json()
        budget = c.put("/api/console/settings/daily_investigation_budget", json={"value": 7})
        level = c.put("/api/console/settings/scenario_level_after", json={"value": 3})
        out_of_range = c.put("/api/console/settings/memory_top_k", json={"value": 99})
        not_whole = c.put("/api/console/settings/memory_top_k", json={"value": 2.5})
        unknown = c.put("/api/console/settings/nope", json={"value": 1})
        live = (
            runtime.detection.detector.config.r4_min_failures,
            runtime.budget.limit,
            runtime.director.config.level_after,
        )
        reset = c.delete("/api/console/settings/detection.r4_min_failures").json()
        after_reset = runtime.detection.detector.config.r4_min_failures
        log = c.get("/api/console/changes", params={"area": "setting"}).json()

    assert listed["detection.r4_min_failures"]["value"] == 3
    assert listed["detection.r4_min_failures"]["group"] == "Detection rules"
    assert (changed["value"], changed["overridden"]) == (5, True)
    assert budget.status_code == level.status_code == 200
    assert live == (5, 7, 3)
    assert out_of_range.status_code == 422 and not_whole.status_code == 422
    assert unknown.status_code == 404
    assert (reset["value"], reset["overridden"], after_reset) == (3, False, 3)
    assert log[0]["summary"] == "R4 failures: 5 → 3 (back to the default)"
    assert log[-1]["before"] == 3 and log[-1]["after"] == 5


def test_settings_and_playbooks_outlive_the_app_and_apply_to_the_next_world(
    tmp_path: Path,
) -> None:
    with app(tmp_path) as c:
        c.put("/api/console/settings/scenario_max_active", json={"value": 2})
        c.post("/api/console/playbooks/R2/lessons", json={"text": "Households share devices."})

    with app(tmp_path) as c:
        max_active = runtime_of(c).director.config.max_active
        r2 = c.get("/api/console/playbooks/R2").json()

    assert max_active == 2
    assert [lesson["text"] for lesson in r2["lessons"]] == ["Households share devices."]


def test_memory_is_searchable_by_rule_decision_and_text(tmp_path: Path) -> None:
    from app.learning.memory import MemoryRecord
    from tests.agent_support import T0

    def record(case_id: str, rule: str, decision: str | None, reason: str | None) -> MemoryRecord:
        return MemoryRecord(
            case_id=case_id,
            rule_id=rule,
            severity=Severity.LOW,
            flag_reason="code wrote this",
            features={},
            typology="no_fraud_found",
            recommended_action="monitor",
            confidence=0.5,
            investigated_at=T0,
            decision=decision,  # type: ignore[arg-type]
            reason=reason,
            reviewer=None if decision is None else "person",
        )

    with app(tmp_path) as c:
        memory = runtime_of(c).memory
        assert memory is not None
        c.portal.call(
            memory.save_many,  # type: ignore[union-attr]
            [
                record("case_a", "R1", "reject", "Salary withdrawal"),
                record("case_b", "R1", "approve", None),
                record("case_c", "R4", None, None),
            ],
        )
        everything = c.get("/api/console/memory").json()
        rejected_r1 = c.get("/api/console/memory", params={"rule": "R1", "decision": "reject"})
        salary = c.get("/api/console/memory", params={"q": "salary"}).json()
        undecided = c.get("/api/console/memory", params={"decision": "none"}).json()

    assert everything["total"] == 3 and everything["enabled"] is True
    assert [r["case_id"] for r in rejected_r1.json()["records"]] == ["case_a"]
    assert [r["case_id"] for r in salary["records"]] == ["case_a"]
    assert [r["case_id"] for r in undecided["records"]] == ["case_c"]
