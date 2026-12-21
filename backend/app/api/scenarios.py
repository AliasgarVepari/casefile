import math
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import AwareDatetime, BaseModel

from app.api.guards import InjectLimit, visitor_address
from app.runtime import Runtime
from app.simulator.scenarios import SCENARIOS, ScenarioUnavailable, UnknownScenario

router = APIRouter()


class ScenarioInfo(BaseModel):
    id: str
    name: str
    description: str
    kind: Literal["fraud", "look_alike"]
    # Offered once the run reaches this level (WorldStatus.scenario_level).
    level: int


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
            level=spec.level,
        )
        for spec in SCENARIOS.values()
    ]


@router.post("/scenarios/{scenario_id}/inject", status_code=202)
async def inject(scenario_id: str, request: Request) -> Injected:
    runtime: Runtime | None = getattr(request.app.state, "runtime", None)
    if scenario_id not in SCENARIOS:
        raise HTTPException(404, f"no scenario {scenario_id}")
    if runtime is None or not runtime.settings.simulator_enabled:
        raise HTTPException(503, "the simulator is not running")
    limit: InjectLimit = request.app.state.inject_limit
    visitor = visitor_address(
        request.client.host if request.client else "unknown",
        request.headers.getlist("x-forwarded-for"),
        trusted_proxies=request.app.state.trusted_proxies,
    )
    wait = limit.wait(visitor)
    if wait is not None:
        seconds = math.ceil(wait)
        interval = f"{limit.per_ip_interval_s:g} seconds"
        raise HTTPException(
            429,
            f"one scenario per visitor every {interval}, and a few a minute overall; "
            f"try again in {seconds} s",
            headers={"Retry-After": str(seconds)},
        )
    try:
        script = await runtime.director.inject(scenario_id)
    except UnknownScenario:  # pragma: no cover - checked above
        raise HTTPException(404, f"no scenario {scenario_id}") from None
    except ScenarioUnavailable as reason:
        raise HTTPException(409, str(reason)) from None
    limit.record(visitor)
    return Injected(
        run_id=script.run_id,
        scenario=script.spec.code,
        name=script.spec.name,
        accounts=script.account_ids,
        started_at=script.start,
    )
