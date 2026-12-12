from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from app.domain.events import Event
from app.runtime import Runtime

router = APIRouter()


def _runtime(request: Request) -> Runtime:
    runtime: Runtime | None = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(503, "the world is not running")
    return runtime


@router.get("/events")
async def list_events(
    request: Request,
    account_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[Event]:
    """The most recent events, oldest first; optionally only one account's."""
    return await _runtime(request).events.query(account_id=account_id, limit=limit)


@router.get("/events/{event_id}")
async def get_event(event_id: str, request: Request) -> Event:
    """One raw event, as stored. The page shows it when an evidence ID is clicked."""
    found = await _runtime(request).events.get_many([event_id])
    if not found:
        raise HTTPException(404, f"no event {event_id}")
    return found[0]
