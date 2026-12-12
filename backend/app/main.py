from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.agent.llm.base import LLMClient
from app.api.cases import router as cases_router
from app.api.events import router as events_router
from app.api.flags import router as flags_router
from app.api.health import router as health_router
from app.api.scenarios import router as scenarios_router
from app.api.stream import StreamLimit
from app.api.stream import router as stream_router
from app.config import Settings, get_settings
from app.runtime import Runtime


def create_app(settings: Settings | None = None, *, llm: LLMClient | None = None) -> FastAPI:
    """`llm` replaces the configured model; tests pass a scripted one."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        runtime = Runtime(settings, llm=llm)
        await runtime.start()
        app.state.runtime = runtime
        try:
            yield
        finally:
            await runtime.stop()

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
    app.state.stream_limit = StreamLimit(settings.stream_max_clients)

    # Mounted last so it never shadows an API route. No CORS middleware: same-origin only.
    if settings.frontend_dist.is_dir():
        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="frontend")

    return app


app = create_app()
