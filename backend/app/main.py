import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import FileResponse, Response
from starlette.types import Scope

from app import __version__
from app.agent.llm.base import LLMClient
from app.api.cases import router as cases_router
from app.api.console import router as console_router
from app.api.events import router as events_router
from app.api.flags import router as flags_router
from app.api.guards import InjectLimit
from app.api.health import router as health_router
from app.api.model_key import router as model_key_router
from app.api.scenarios import router as scenarios_router
from app.api.scorecard import router as scorecard_router
from app.api.stream import StreamLimit
from app.api.stream import router as stream_router
from app.cases.agents import DailyBudget
from app.cases.visitor_keys import KeyedModels
from app.config import Settings, get_settings
from app.console import Console
from app.metrics import Metrics
from app.runtime import Runtime, build_visitor_keys
from app.world_reset import WorldKeeper


class FrontendFiles(StaticFiles):
    """The built page. Vite puts a content hash in every asset's name, so assets can be cached
    for good; the page itself is revalidated, or a browser keeps loading the previous build."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if path.startswith("assets/") and response.status_code == 200:
            response.headers["cache-control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["cache-control"] = "no-cache"
        return response


def create_app(
    settings: Settings | None = None,
    *,
    llm: LLMClient | None = None,
    visitor_models: Mapping[str, KeyedModels] | None = None,
) -> FastAPI:
    """`llm` replaces the configured model and `visitor_models` the providers that visitors'
    own keys may be for; tests pass fakes."""
    settings = settings or get_settings()
    metrics = Metrics()
    budget = DailyBudget(settings.daily_investigation_budget)
    visitor_keys = build_visitor_keys(settings, visitor_models)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Outlives every world: playbooks, lesson drafts, settings and the change log.
        console = Console(settings)
        await console.open()
        budget.limit = int(console.settings.value("daily_investigation_budget"))
        app.state.console = console
        keeper = WorldKeeper(
            app.state,
            lambda: Runtime(
                console.world_settings(),
                llm=llm,
                metrics=metrics,
                budget=budget,
                visitor_keys=visitor_keys,
                console=console,
            ),
            settings,
        )
        try:
            await keeper.start()
            app.state.world = keeper
            resets = asyncio.create_task(keeper.run(), name="world-reset")
            try:
                yield
            finally:
                resets.cancel()
                await asyncio.gather(resets, return_exceptions=True)
                await keeper.stop()
        finally:
            await console.close()

    app = FastAPI(
        title="Casefile",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.include_router(health_router, prefix="/api")
    app.include_router(scenarios_router, prefix="/api")
    app.include_router(flags_router, prefix="/api")
    app.include_router(cases_router, prefix="/api")
    app.include_router(events_router, prefix="/api")
    app.include_router(stream_router, prefix="/api")
    app.include_router(scorecard_router, prefix="/api")
    app.include_router(model_key_router, prefix="/api")
    app.include_router(console_router, prefix="/api")
    app.state.stream_limit = StreamLimit(settings.stream_max_clients)
    app.state.trusted_proxies = settings.trusted_proxies
    app.state.visitor_keys = visitor_keys
    # Each attempt asks the provider about a key, so attempts are spaced out per address.
    app.state.key_limit = InjectLimit(
        per_ip_interval_s=settings.key_attempt_interval_s, per_minute=0
    )
    app.state.inject_limit = InjectLimit(
        per_ip_interval_s=settings.inject_interval_per_ip_s,
        per_minute=settings.inject_per_minute,
    )

    @app.get("/metrics", include_in_schema=False)
    async def prometheus() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    # Mounted last so it never shadows an API route. No CORS middleware: same-origin only.
    if settings.frontend_dist.is_dir():
        page = settings.frontend_dist / "index.html"

        # The console is a second view of the same page, chosen by its path.
        @app.get("/console", include_in_schema=False)
        async def console_page() -> Response:
            return FileResponse(page, headers={"cache-control": "no-cache"})

        app.mount("/", FrontendFiles(directory=settings.frontend_dist, html=True), name="frontend")

    return app


app = create_app()
