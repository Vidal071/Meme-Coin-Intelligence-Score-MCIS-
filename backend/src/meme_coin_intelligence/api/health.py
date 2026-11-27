"""GET /health."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from meme_coin_intelligence.core.logging import get_logger
from meme_coin_intelligence.db.session import check_database

router = APIRouter()
logger = get_logger("api.health")


@router.get("/health")
def health(request: Request) -> JSONResponse:
    try:
        check_database(request.app.state.engine)
    except (SQLAlchemyError, OSError) as exc:
        logger.error("database health check failed", extra={"error_type": type(exc).__name__})
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "database": "unavailable"},
        )
    return JSONResponse(status_code=200, content={"status": "ok", "database": "ok"})
