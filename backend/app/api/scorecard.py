from fastapi import APIRouter, HTTPException, Request

from app.runtime import Runtime
from app.scoring.live import live_scorecard
from app.scoring.scorecard import Pricing, Scorecard

router = APIRouter()


@router.get("/scorecard")
async def scorecard(request: Request) -> Scorecard:
    """Rules and agent against the simulator's ground truth, for this world so far."""
    runtime: Runtime | None = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(503, "the world is not running")
    settings = runtime.settings
    return await live_scorecard(
        runtime.ground_truth,
        runtime.flags,
        runtime.cases,
        runtime.events,
        Pricing(
            input_usd_per_million=settings.llm_usd_per_million_input_tokens,
            output_usd_per_million=settings.llm_usd_per_million_output_tokens,
            by_model=settings.model_prices,
        ),
    )
