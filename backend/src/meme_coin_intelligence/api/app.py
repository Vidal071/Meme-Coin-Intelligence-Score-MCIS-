"""Application factory."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from starlette.responses import Response

from meme_coin_intelligence.api.feeds import router as feeds_router
from meme_coin_intelligence.api.health import router as health_router
from meme_coin_intelligence.api.mcis import router as mcis_router
from meme_coin_intelligence.api.operations import router as operations_router
from meme_coin_intelligence.api.paper_trading import router as paper_trading_router
from meme_coin_intelligence.core.config import Settings, get_settings
from meme_coin_intelligence.core.logging import (
    configure_logging,
    reset_correlation_id,
    set_correlation_id,
)
from meme_coin_intelligence.db.session import create_db_engine


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    engine = create_db_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(title="meme-coin-intelligence", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.middleware("http")(_bind_correlation_id)
    app.include_router(health_router)
    app.include_router(feeds_router)
    app.include_router(operations_router)
    app.include_router(mcis_router)
    app.include_router(paper_trading_router)
    return app


async def _bind_correlation_id(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    incoming = request.headers.get("x-correlation-id")
    correlation_id = incoming if incoming and incoming.strip() else str(uuid4())
    token = set_correlation_id(correlation_id)
    try:
        response = await call_next(request)
    finally:
        reset_correlation_id(token)
    response.headers["x-correlation-id"] = correlation_id
    return response


app = create_app()
