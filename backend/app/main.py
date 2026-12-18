"""Application factory (spec 02 §1)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.analyses import router as analyses_router
from app.api.generations import router as generations_router
from app.api.health import router as health_router
from app.api.session import router as session_router
from app.core.config import Settings, get_settings
from app.core.container import Container, build_container
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import (
    BodySizeLimitMiddleware,
    CsrfHeaderMiddleware,
    RequestContextMiddleware,
    UnhandledErrorMiddleware,
)
from app.graph.checkpoint import open_checkpoints
from app.graph.runtime import Runtime, build_runtime
from app.services.ats.evaluator import RuleBasedAts
from app.services.render.renderer import LibreOfficeRenderer

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    settings = settings or (container.settings if container else get_settings())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned = None
        runtime: Runtime | None = None
        checkpoints = None
        if getattr(app.state, "container", None) is None:
            owned = app.state.container = build_container(settings)
            checkpoints = await open_checkpoints(settings.database_url)
            if owned.llm is None:  # build_container always sets it
                raise RuntimeError("LLM client missing")
            runtime = build_runtime(
                db=owned.db,
                store=owned.store,
                llm=owned.llm,
                settings=settings,
                checkpointer=checkpoints.saver,
                renderer=LibreOfficeRenderer(settings),
                ats=RuleBasedAts(settings.cv_font_ltr, (settings.cv_font_ar, settings.cv_font_he)),
            )
            owned.queue = runtime.runner
            owned.delete_threads = checkpoints.delete_threads
            await runtime.resume_pending()
        try:
            yield
        finally:
            if runtime is not None:
                await runtime.runner.aclose()
            if checkpoints is not None:
                await checkpoints.aclose()
            if owned is not None:
                await owned.aclose()

    configure_logging(json=settings.app_env != "development")
    docs = not settings.is_production  # DEP-03: no interactive docs in production
    app = FastAPI(
        title="AI CV Match & Optimize API",
        version=__version__,
        docs_url=f"{API_PREFIX}/docs" if docs else None,
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json" if docs else None,
        lifespan=lifespan,
    )
    app.state.container = container

    install_error_handlers(app)
    app.include_router(health_router, prefix=API_PREFIX)
    app.include_router(session_router, prefix=API_PREFIX)
    app.include_router(analyses_router, prefix=API_PREFIX)
    app.include_router(generations_router, prefix=API_PREFIX)

    # Starlette: the last middleware added is the outermost.
    app.add_middleware(UnhandledErrorMiddleware)
    app.add_middleware(CsrfHeaderMiddleware, protected_prefix=API_PREFIX)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["content-type", "x-requested-with", "x-request-id"],
        expose_headers=["x-request-id", "retry-after", "content-disposition"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware, hsts=settings.is_production)
    return app
