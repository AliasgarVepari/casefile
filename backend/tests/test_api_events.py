"""Raw events over HTTP: the feed's backlog, and the event behind an evidence ID."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from tests.test_api_cases import runtime_of, wait_for
from tests.test_runtime import fast_settings


def test_recent_events_oldest_first_and_one_by_id(tmp_path: Path) -> None:
    with TestClient(create_app(fast_settings(tmp_path))) as c:
        wait_for(lambda: runtime_of(c).writer.events_stored >= 30)
        recent = c.get("/api/events", params={"limit": 20}).json()
        one = c.get(f"/api/events/{recent[-1]['event_id']}")
        missing = c.get("/api/events/evt_nope")

    assert len(recent) == 20
    assert [e["event_id"] for e in recent] == sorted(e["event_id"] for e in recent)
    assert one.status_code == 200
    assert one.json() == recent[-1]
    assert missing.status_code == 404


def test_events_of_one_account(tmp_path: Path) -> None:
    with TestClient(create_app(fast_settings(tmp_path))) as c:
        wait_for(lambda: runtime_of(c).writer.events_stored >= 30)
        account = c.get("/api/events", params={"limit": 1}).json()[0]["account_id"]
        theirs = c.get("/api/events", params={"account_id": account}).json()
        too_many = c.get("/api/events", params={"limit": 5000})

    assert theirs
    assert {e["account_id"] for e in theirs} == {account}
    assert too_many.status_code == 422
