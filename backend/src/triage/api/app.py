"""FastAPI application factory.

Run locally with:
    uv run uvicorn triage.api.app:create_app --factory --reload
"""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import Depends, FastAPI

from triage import __version__
from triage.api.auth import require_api_key
from triage.api.errors import register_exception_handlers
from triage.api.middleware import RequestContextMiddleware
from triage.api.routers import health, metrics, tickets
from triage.config import Settings, get_settings
from triage.db.engine import create_db_engine
from triage.logging import configure_logging, get_logger
from triage.tickets.factory import TicketServiceFactory, build_ticket_service

logger = get_logger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    ticket_service_factory: TicketServiceFactory = build_ticket_service,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_db_engine(settings)
        app.state.engine = engine
        async with AsyncExitStack() as stack:
            try:
                app.state.ticket_service = await ticket_service_factory(settings, engine, stack)
                logger.info("startup", environment=settings.environment, version=__version__)
                yield
            finally:
                await stack.aclose()
                await engine.dispose()
                logger.info("shutdown")

    app = FastAPI(
        title="Triage API",
        version=__version__,
        lifespan=lifespan,
        # Interactive docs are a development convenience, not exposed when deployed.
        docs_url=None if settings.is_deployed else "/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)
    app.include_router(health.router)
    authenticated = [Depends(require_api_key)]
    app.include_router(tickets.router, dependencies=authenticated)
    app.include_router(metrics.router, dependencies=authenticated)
    return app
