from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import AwareDatetime, BaseModel

from app.runtime import Runtime
from app.simulator.scenarios import CATALOGUE, ScenarioUnavailable, UnknownScenario

router = APIRouter()


class ScenarioInfo(BaseModel):
    id: str
    name: str
    description: str
    kind: Literal["fraud", "look_alike"]


class Injected(BaseModel):
    run_id: str
    scenario: str
    name: str
    # Shown so the page can point at them. The visitor chose the scenario, so this reveals
    # nothing to them; detection and the agent never see this response.
    accounts: list[str]
    started_at: AwareDatetime


@router.get("/scenarios")
async def list_scenarios() -> list[ScenarioInfo]:
    return [
        ScenarioInfo(
            id=spec.code,
            name=spec.name,
            description=spec.description,
            kind="fraud" if spec.fraud else "look_alike",
        )
        for spec in CATALOGUE.values()
    ]


@router.post("/scenarios/{scenario_id}/inject", status_code=202)
async def inject(scenario_id: str, request: Request) -> Injected:
    runtime: Runtime | None = getattr(request.app.state, "runtime", None)
    if scenario_id not in CATALOGUE:
        raise HTTPException(404, f"no scenario {scenario_id}")
    if runtime is None or not runtime.settings.simulator_enabled:
        raise HTTPException(503, "the simulator is not running")
    try:
        script = await runtime.director.inject(scenario_id)
    except UnknownScenario:  # pragma: no cover - checked above
        raise HTTPException(404, f"no scenario {scenario_id}") from None
    except ScenarioUnavailable as reason:
        raise HTTPException(409, str(reason)) from None
    return Injected(
        run_id=script.run_id,
        scenario=script.spec.code,
        name=script.spec.name,
        accounts=script.account_ids,
        started_at=script.start,
    )
