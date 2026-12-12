from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from app.domain.flags import Flag, FlagStatus
from app.runtime import Runtime

router = APIRouter()


@router.get("/flags")
async def list_flags(
    request: Request,
    status: FlagStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[Flag]:
    """Flags raised by the detection rules, newest first."""
    runtime: Runtime | None = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(503, "the world is not running")
    return await runtime.flags.list(status=status, limit=limit)
