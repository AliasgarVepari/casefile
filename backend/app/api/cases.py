from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from app.cases.queue import AgentOff, CaseNotFound, CaseNotQueued
from app.domain.cases import CaseFile, CaseStatus
from app.runtime import Runtime

router = APIRouter()


def _runtime(request: Request) -> Runtime:
    runtime: Runtime | None = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(503, "the world is not running")
    return runtime


@router.get("/cases")
async def list_cases(
    request: Request,
    status: CaseStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[CaseFile]:
    """Case files, newest first: one per flag, with its status, report and trace."""
    return await _runtime(request).cases.list(status=status, limit=limit)


@router.get("/cases/{case_id}")
async def get_case(case_id: str, request: Request) -> CaseFile:
    case = await _runtime(request).cases.get(case_id)
    if case is None:
        raise HTTPException(404, f"no case {case_id}")
    return case


@router.post("/cases/{case_id}/investigate", status_code=202)
async def investigate(case_id: str, request: Request) -> CaseFile:
    """Investigate a queued case now. This is how a low-severity flag gets looked at."""
    try:
        return await _runtime(request).investigations.request(case_id)
    except CaseNotFound:
        raise HTTPException(404, f"no case {case_id}") from None
    except AgentOff:
        raise HTTPException(503, "no model is configured, so nothing can be investigated") from None
    except CaseNotQueued as status:
        raise HTTPException(409, f"the case is {status}, not queued") from None
