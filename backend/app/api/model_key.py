"""`PUT` and `DELETE /api/model-key/{visitor}`: a visitor lends the site their own model key.

Owner's decision (13 Dec 2026). The key arrives in the request body over HTTPS with the name
of the provider it is for, is checked with that provider, and is then held in memory by
`VisitorKeys` for as long as that visitor's stream is open. No response repeats it, including
the ones that refuse it: the body is read by hand so that a validation error cannot echo what
was sent.
"""

import math
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from app.api.guards import InjectLimit, visitor_address
from app.cases.visitor_keys import (
    VISITOR_ID,
    BadKey,
    KeyState,
    NotConnected,
    TooManyKeys,
    VisitorKeys,
)

router = APIRouter()
MAX_BODY_BYTES = 1024


def _keys(request: Request, visitor: str) -> VisitorKeys:
    if not VISITOR_ID.fullmatch(visitor):
        raise HTTPException(404, "no such visitor")
    keys: VisitorKeys = request.app.state.visitor_keys
    return keys


async def _sent(request: Request) -> tuple[str, str | None]:
    """The key and, if the visitor named one, the provider it is for."""
    wanted = 'send {"key": "...", "provider": "..."}'
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(422, wanted)
    try:
        sent: Any = await request.json()
    except ValueError:
        sent = None
    key = sent.get("key") if isinstance(sent, dict) else None
    provider = sent.get("provider") if isinstance(sent, dict) else None
    if not isinstance(key, str) or not isinstance(provider, str | None):
        raise HTTPException(422, wanted)
    return key.strip(), provider


@router.put("/model-key/{visitor}")
async def lend(visitor: str, request: Request) -> KeyState:
    """Use this visitor's own model key for live investigations while their page is open."""
    keys = _keys(request, visitor)
    key, provider = await _sent(request)
    if not keys.enabled:
        raise HTTPException(503, "this site does not take visitors' keys")
    limit: InjectLimit = request.app.state.key_limit
    address = visitor_address(
        request.client.host if request.client else "unknown",
        request.headers.getlist("x-forwarded-for"),
        trusted_proxies=request.app.state.trusted_proxies,
    )
    wait = limit.wait(address)
    if wait is not None:
        seconds = math.ceil(wait)
        raise HTTPException(429, f"try again in {seconds} s", headers={"Retry-After": str(seconds)})
    limit.record(address)
    try:
        return await keys.add(visitor, key, provider)
    except NotConnected:
        raise HTTPException(409, "open the page first: a key lasts as long as it is open") from None
    except TooManyKeys:
        raise HTTPException(503, "the site is holding as many visitors' keys as it will") from None
    except BadKey as why:
        raise HTTPException(400, str(why)) from None


@router.delete("/model-key/{visitor}", status_code=204)
async def forget(visitor: str, request: Request) -> Response:
    """Forget this visitor's key now. Investigations already running with it finish."""
    _keys(request, visitor).remove(visitor)
    return Response(status_code=204)
