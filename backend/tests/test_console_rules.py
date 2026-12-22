"""Rules and rule proposals in the console (docs/design.md, sections 7 and 8), through the API
of a running world: collected data, backtests, a round of proposals, approving a change into a
rule (live or in dry run), switching rules, restoring versions, and the investigator told what
an approved rule looks for."""

import copy
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.agent.llm.base import ModelTurn
from app.agent.llm.fake import Request, ScriptedLLM, call
from app.bus.topics import FLAGS
from app.domain.flags import Flag, Severity
from app.learning.proposals import SYSTEM as PROPOSAL_SYSTEM
from app.main import create_app
from tests.agent_support import honest
from tests.rule_examples import STRUCTURING
from tests.test_api_cases import case_for, runtime_of, wait_for
from tests.test_runtime import fast_settings

# Matches ordinary trading: a rule that is sure to fire in any running world.
BUSY = {
    "name": "Any trade",
    "description": "Every account that opens a trade.",
    "typology": "mirror_trading",
    "on": "trade_opened",
    "group_by": "account",
    "window_s": 30,
    "conditions": [{"measure": {"of": "count", "event": "trade_opened"}, "op": ">=", "value": 1}],
    "severity": "high",
}
THRESHOLD = {"kind": "threshold", "reasoning": "R4 fires late.", "rule_id": "R4",
             "setting": "r4_window_s", "value": 90}  # fmt: skip


def everyone(*changes: dict[str, Any]) -> Any:
    """The honest investigator, and a proposer that submits these changes straight away."""

    def policy(request: Request) -> ModelTurn:
        if request.system != PROPOSAL_SYSTEM:
            return honest(request)
        return call("submit_proposal", summary="Two changes.", changes=list(changes))

    return policy


def app(
    tmp_path: Path, *changes: dict[str, Any], **overrides: Any
) -> tuple[TestClient, ScriptedLLM]:
    llm = ScriptedLLM(everyone(*changes))
    settings = fast_settings(tmp_path, **overrides)
    return TestClient(create_app(settings, llm=llm)), llm


def collected(c: TestClient, at_least: int = 200) -> dict[str, Any]:
    return wait_for(
        lambda: (r := c.get("/api/console/collected").json())["events"] >= at_least and r
    )


def proposed(c: TestClient) -> dict[str, Any]:
    assert c.post("/api/console/proposals/run").status_code == 202
    return wait_for(lambda: next(iter(c.get("/api/console/proposals").json()), None))


def test_the_world_is_collected_and_a_change_can_be_backtested(tmp_path: Path) -> None:
    c, _ = app(tmp_path)
    with c:
        found = collected(c)
        assert found["accounts"] > 0 and found["max_events"] == 200_000
        assert found["totals"]["events"] >= found["events"]

        result = c.post("/api/console/backtest", json={"kind": "new_rule", "definition": BUSY})
        assert result.status_code == 200
        assert result.json()["events"] >= 200 and result.json()["flagged"]["groups"] > 0

        bad = c.post("/api/console/backtest",
                     json={"kind": "new_rule", "definition": {**BUSY, "window_s": 0}})  # fmt: skip
        assert bad.status_code == 422 and "window_s" in bad.json()["detail"]
        wrong = c.post("/api/console/backtest",
                       json={"kind": "threshold", "rule_id": "R1", "setting": "r4_window_s",
                             "value": 30})  # fmt: skip
        assert wrong.status_code == 422
        unknown = c.post("/api/console/backtest", json={"kind": "switch_off", "rule_id": "N7"})
        assert unknown.status_code == 404

        language = c.get("/api/console/rules/language").json()
        assert language["fields"]["withdrawal_requested"]["new_destination"]["kind"] == "flag"
        assert language["max_window_s"] == 3600


def test_a_proposal_is_approved_into_a_live_rule_that_flags_and_is_explained(
    tmp_path: Path,
) -> None:
    c, llm = app(tmp_path, {"kind": "new_rule", "reasoning": "Busy.", "definition": BUSY},
                 THRESHOLD)  # fmt: skip
    with c:
        collected(c)
        proposal = proposed(c)
        assert proposal["status"] == "waiting" and proposal["cause"] == "manual"
        rule_change, threshold = proposal["changes"]
        assert rule_change["backtest"]["flagged"]["groups"] > 0
        pid = proposal["proposal_id"]

        approved = c.post(f"/api/console/proposals/{pid}/changes/c1/approve",
                          json={"mode": "live", "note": "Try it."})  # fmt: skip
        assert approved.status_code == 200
        change = approved.json()["change"]
        assert change["status"] == "approved" and change["rule_id"] == "N1"
        assert change["applied"] == "added N1, live"
        again = c.post(f"/api/console/proposals/{pid}/changes/c1/approve", json={})
        assert again.status_code == 409

        rules = {r["rule_id"]: r for r in c.get("/api/console/rules").json()}
        assert rules["N1"]["mode"] == "live" and rules["N1"]["proposal_id"] == pid
        assert [r.rule_id for r in runtime_of(c).detection.detector.data_rules] == ["N1"]
        assert "N1" in [p["name"] for p in c.get("/api/console/playbooks").json()]

        # The rule now raises flags of its own, and the investigator is told what it means.
        finished = ("awaiting_review", "approved", "rejected")

        def n1_case() -> dict[str, Any] | None:
            cases = c.get("/api/cases").json()
            return next(
                (k for k in cases if k["flag"]["rule_id"] == "N1" and k["status"] in finished),
                None,
            )

        case = wait_for(n1_case, 20)
        assert case["flag"]["reason"].startswith("Any trade. trade_opened events: ")
        told = [r.system for r in llm.requests if "rule that raised this flag, N1" in r.system]
        assert told and "Every account that opens a trade." in told[0]

        rejected = c.post(f"/api/console/proposals/{pid}/changes/c2/reject",
                          json={"note": "Not now."})  # fmt: skip
        assert rejected.json()["proposal"]["status"] == "decided"
        areas = [e["summary"] for e in c.get("/api/console/changes?area=rule").json()]
        assert any("approved new rule Any trade" in s for s in areas)
        assert any("rejected r4_window_s 60 → 90" in s for s in areas)


def test_a_rule_in_dry_run_records_what_it_would_flag_and_raises_nothing(
    tmp_path: Path,
) -> None:
    c, _ = app(tmp_path, {"kind": "new_rule", "reasoning": "Busy.", "definition": BUSY})
    with c:
        collected(c)
        pid = proposed(c)["proposal_id"]
        c.post(f"/api/console/proposals/{pid}/changes/c1/approve", json={"mode": "dry_run"})

        dry = wait_for(lambda: (r := c.get("/api/console/rules/N1/dry-runs").json())["total"]
                       >= 3 and r)  # fmt: skip
        assert all(d["flag"]["rule_id"] == "N1" for d in dry["dry_runs"])
        assert all(d["flag"]["flag_id"].startswith("dry_") for d in dry["dry_runs"])
        assert not [f for f in runtime_of(c).detection.detector.open_flags if f.rule_id == "N1"]
        assert c.get("/api/console/rules").json()[-1]["dry_runs"] >= 3

        live = c.post("/api/console/rules/N1/mode", json={"mode": "live"}).json()
        assert live["mode"] == "live" and live["version"] == 2
        off = c.post("/api/console/rules/N1/mode", json={"mode": "off"}).json()
        assert off["version"] == 3
        assert "N1" in runtime_of(c).detection.detector.switched_off
        back = c.post("/api/console/rules/N1/restore", json={"version": 1}).json()
        assert back["mode"] == "dry_run" and back["version"] == 4

        edited = copy.deepcopy(BUSY)
        edited["window_s"] = 10
        changed = c.put("/api/console/rules/N1", json={"definition": edited})
        assert changed.status_code == 200 and changed.json()["definition"]["window_s"] == 10
        refused = c.put("/api/console/rules/N1", json={"definition": {**BUSY, "on": "login"}})
        assert refused.status_code == 422
        versions = [v["version"] for v in c.get("/api/console/rules/N1/versions").json()]
        assert versions == [5, 4, 3, 2, 1]


def test_an_edited_change_is_checked_and_applied_as_edited(tmp_path: Path) -> None:
    c, _ = app(tmp_path, {"kind": "new_rule", "reasoning": "Busy.", "definition": BUSY},
               THRESHOLD)  # fmt: skip
    with c:
        collected(c)
        pid = proposed(c)["proposal_id"]
        bad = c.post(f"/api/console/proposals/{pid}/changes/c1/approve",
                     json={"definition": {**BUSY, "typology": "no_fraud_found"}})  # fmt: skip
        assert bad.status_code == 422
        good = c.post(f"/api/console/proposals/{pid}/changes/c1/approve",
                      json={"definition": STRUCTURING})  # fmt: skip
        assert good.json()["change"]["edited"] is True
        assert good.json()["change"]["definition"]["name"] == "Structured cash-out"
        assert c.get("/api/console/rules").json()[-1]["mode"] == "dry_run"  # the default

        out_of_range = c.post(f"/api/console/proposals/{pid}/changes/c2/approve",
                              json={"value": 99_999})  # fmt: skip
        assert out_of_range.status_code == 422
        moved = c.post(f"/api/console/proposals/{pid}/changes/c2/approve", json={"value": 75})
        assert moved.json()["change"]["applied"] == "r4_window_s set to 75"
        assert runtime_of(c).detection.detector.config.r4_window_s == 75
        r4 = c.get("/api/console/rules/R4/versions").json()
        assert [v["version"] for v in r4] == [1, 0]
        assert r4[0]["thresholds"]["r4_window_s"] == 75 and r4[0]["proposal_id"] == pid

        restored = c.post("/api/console/rules/R4/restore", json={"version": 0}).json()
        assert restored["thresholds"]["r4_window_s"] == 60
        assert runtime_of(c).detection.detector.config.r4_window_s == 60
        setting = {s["name"]: s for s in c.get("/api/console/settings").json()}
        assert setting["detection.r4_window_s"]["value"] == 60


def test_a_built_in_rule_can_be_switched_off_but_never_put_in_dry_run(tmp_path: Path) -> None:
    c, _ = app(tmp_path)
    with c:
        assert c.post("/api/console/rules/R3/mode", json={"mode": "dry_run"}).status_code == 422
        off = c.post("/api/console/rules/R3/mode", json={"mode": "off"}).json()
        assert off["mode"] == "off" and off["version"] == 1
        assert "R3" in runtime_of(c).detection.detector.switched_off
        assert c.post("/api/console/rules/R9/mode", json={"mode": "off"}).status_code == 404
        threshold = c.put("/api/console/settings/detection.r1_window_s", json={"value": 90})
        assert threshold.status_code == 200
        r1 = c.get("/api/console/rules/R1/versions").json()
        assert r1[0]["thresholds"]["r1_window_s"] == 90


def test_the_round_view_and_schedule(tmp_path: Path) -> None:
    c, _ = app(tmp_path)
    with c:
        view = c.get("/api/console/proposals/round").json()
        assert view["schedule"]["trigger"] == "time" and view["schedule"]["every"] == 30
        assert view["rounds_left_today"] == 3 and view["running"] is False
        assert view["due_in"].startswith("in 30 days")
        bad = c.put("/api/console/proposals/schedule", json={"trigger": "events", "every": 5})
        assert bad.status_code == 422
        good = c.put("/api/console/proposals/schedule", json={"trigger": "events", "every": 1000})
        assert good.json()["schedule"]["trigger"] == "events"
        assert good.json()["unit"] == "events"
        assert c.get("/api/console/proposals/nope").status_code == 404


def test_a_round_with_no_model_is_kept_saying_why(tmp_path: Path) -> None:
    settings = fast_settings(tmp_path)
    with TestClient(create_app(settings)) as c:
        assert c.post("/api/console/proposals/run").status_code == 202
        failed = wait_for(lambda: next(iter(c.get("/api/console/proposals").json()), None))
        assert failed["status"] == "failed"
        assert failed["problem"] == "no proposal: no model key is configured"
        view = c.get("/api/console/proposals/round").json()
        assert view["problem"] == failed["problem"]


def test_a_round_on_request_is_refused_once_the_day_s_rounds_are_used(tmp_path: Path) -> None:
    settings = fast_settings(tmp_path, proposal_rounds_per_day=0)
    with TestClient(create_app(settings)) as c:
        refused = c.post("/api/console/proposals/run")
        assert refused.status_code == 409
        assert refused.json()["detail"] == "today's rounds of rule proposals are used up"
        assert c.get("/api/console/proposals").json() == []


def test_the_trigger_starts_a_round_by_itself(tmp_path: Path) -> None:
    c, _ = app(tmp_path, THRESHOLD)
    with c:
        runtime = runtime_of(c)
        c.put("/api/console/proposals/schedule", json={"trigger": "events", "every": 1000})
        collected(c, 1_200)
        c.portal.call(_check_now, runtime)
        found = wait_for(lambda: next(iter(c.get("/api/console/proposals").json()), None))
        assert found["cause"] == "events"


async def _check_now(runtime: Any) -> None:
    console = runtime.console
    totals = await console.collected.totals()
    schedule = await console.proposals.schedule(console.now(), totals)
    assert schedule.due(console.now(), totals)
    console.start_round(schedule.trigger, runtime)


def test_a_flag_of_a_rule_nobody_approved_is_still_investigated(tmp_path: Path) -> None:
    """A world can meet flags of a rule the console no longer has (a restored learning file):
    they are investigated like any other, with no rule section in the prompt."""
    c, llm = app(tmp_path)
    with c:
        runtime = runtime_of(c)
        wait_for(lambda: runtime.writer.events_stored > 20)
        (event,) = c.portal.call(lambda: runtime.events.query(limit=1))  # type: ignore[union-attr]
        flag = Flag(flag_id="flg_n7", rule_id="N7", account_ids=[event.account_id],
                    triggering_event_ids=[event.event_id], severity=Severity.HIGH,
                    reason="Old rule. Something: 1.", created_at=event.occurred_at)  # fmt: skip
        c.portal.call(runtime.bus.publish, FLAGS, flag)  # type: ignore[union-attr]
        case = wait_for(lambda: case_for(c, ["flg_n7"], "awaiting_review"))
        assert case["flag"]["rule_id"] == "N7"
        opening = [r.history[0] for r in llm.requests if r.system != PROPOSAL_SYSTEM]
        assert any("N7 rule approved from an AI proposal" in str(o) for o in opening)
