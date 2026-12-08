from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app import __version__
from app.runtime import Runtime, WorldStatus

router = APIRouter()


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    version: str
    # Absent only when the app's background world is not running.
    world: WorldStatus | None


@router.get("/health")
async def health(request: Request) -> Health:
    runtime: Runtime | None = getattr(request.app.state, "runtime", None)
    return Health(version=__version__, world=runtime.status() if runtime else None)
