import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_app
from app.runtime import Runtime
from tests.test_runtime import fast_settings

CODES = ["F1", "F2", "F3", "F4", "F5", "D1", "D2", "D3", "D4"]


def client(tmp_path: Path, **overrides: Any) -> TestClient:
    return TestClient(create_app(fast_settings(tmp_path, **overrides)))


def runtime_of(test_client: TestClient) -> Runtime:
    return test_client.app.state.runtime  # type: ignore[attr-defined,no-any-return]


def wait_for(condition: Any, seconds: float = 5) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def test_the_menu_lists_every_scenario(tmp_path: Path) -> None:
    with client(tmp_path) as c:
        listed = c.get("/api/scenarios").json()

    first = [s for s in listed if s["level"] == 1]
    assert [s["id"] for s in first] == CODES
    assert {s["kind"] for s in first[:5]} == {"fraud"}
    assert {s["kind"] for s in first[5:]} == {"look_alike"}
    assert {s["level"] for s in listed} == {1, 2, 3}  # harder ones: tests/test_scenario_levels.py
    assert all(s["name"] and s["description"] for s in listed)


def test_injecting_starts_the_scenario_and_records_its_ground_truth(tmp_path: Path) -> None:
    with client(tmp_path) as c:
        wait_for(lambda: runtime_of(c).status().price_source is not None)
        response = c.post("/api/scenarios/F4/inject")
        body = response.json()
        runtime = runtime_of(c)
        wait_for(lambda: runtime.writer.events_stored > 0 and _stored_for(c, body["accounts"]))
        record = c.portal.call(runtime.ground_truth.get, body["run_id"])  # type: ignore[union-attr]

    assert response.status_code == 202
    assert body["scenario"] == "F4"
    assert body["name"] == "Card testing"
    assert len(body["accounts"]) == 1
    assert record is not None
    assert record.scenario == "F4" and record.origin == "injected"
    assert record.account_ids == body["accounts"]


def _stored_for(c: TestClient, accounts: list[str]) -> bool:
    runtime = runtime_of(c)
    events = c.portal.call(lambda: runtime.events.query(account_id=accounts[0]))  # type: ignore[union-attr]
    return bool(events)


def test_an_unknown_scenario_is_not_found(tmp_path: Path) -> None:
    with client(tmp_path) as c:
        response = c.post("/api/scenarios/F9/inject")

    assert response.status_code == 404


def test_when_too_many_are_running_injection_is_refused(tmp_path: Path) -> None:
    with client(tmp_path, scenario_max_active=1, inject_interval_per_ip_s=0) as c:
        first = c.post("/api/scenarios/F5/inject")
        second = c.post("/api/scenarios/D3/inject")

    assert first.status_code == 202
    assert second.status_code == 409
    assert "running" in second.json()["detail"]


def test_with_the_simulator_off_nothing_can_be_injected(tmp_path: Path) -> None:
    with client(tmp_path, simulator_enabled=False) as c:
        response = c.post("/api/scenarios/F1/inject")

    assert response.status_code == 503


def test_health_counts_running_scenarios(tmp_path: Path) -> None:
    with client(tmp_path) as c:
        before = c.get("/api/health").json()["world"]["scenarios_running"]
        c.post("/api/scenarios/D4/inject")
        after = c.get("/api/health").json()["world"]["scenarios_running"]

    assert (before, after) == (0, 1)


def test_one_visitor_can_inject_once_every_twenty_seconds(tmp_path: Path) -> None:
    with client(tmp_path) as c:
        wait_for(lambda: runtime_of(c).status().price_source is not None)
        first = c.post("/api/scenarios/D4/inject")
        second = c.post("/api/scenarios/D1/inject")

    assert first.status_code == 202
    assert second.status_code == 429
    assert 0 < int(second.headers["retry-after"]) <= 20
    assert "20 seconds" in second.json()["detail"]


def test_a_refused_injection_does_not_use_up_the_visitors_turn(tmp_path: Path) -> None:
    with client(tmp_path, simulator_enabled=False) as c:
        refused = c.post("/api/scenarios/F1/inject")
        again = c.post("/api/scenarios/F1/inject")

    assert (refused.status_code, again.status_code) == (503, 503)


def test_behind_a_proxy_visitors_are_told_apart_and_cannot_pick_an_address(
    tmp_path: Path,
) -> None:
    with client(tmp_path, trusted_proxies=1) as c:
        wait_for(lambda: runtime_of(c).status().price_source is not None)
        first = c.post("/api/scenarios/D4/inject", headers={"x-forwarded-for": "203.0.113.7"})
        other = c.post("/api/scenarios/D3/inject", headers={"x-forwarded-for": "198.51.100.2"})
        spoofed = c.post(
            "/api/scenarios/D1/inject", headers={"x-forwarded-for": "1.2.3.4, 203.0.113.7"}
        )

    assert (first.status_code, other.status_code, spoofed.status_code) == (202, 202, 429)
