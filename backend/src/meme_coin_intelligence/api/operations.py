"""Admin view of collector runs. The API key comes from the environment."""

import secrets
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request
from sqlalchemy.orm import Session

from meme_coin_intelligence.services.collector_report import build_collector_report

router = APIRouter(prefix="/api/v1")


@router.get("/operations/collector")
def collector_operations(
    request: Request,
    x_admin_key: Annotated[str | None, Header()] = None,
) -> dict:
    if not admin_authorized(request.app.state.settings.admin_api_key, x_admin_key):
        raise HTTPException(status_code=401, detail="unauthorized")
    with Session(request.app.state.engine) as session:
        return build_collector_report(
            session,
            now=datetime.now(UTC),
            limit=request.app.state.settings.operations_run_limit,
        )


def admin_authorized(expected: str, provided: str | None) -> bool:
    if not expected or not provided:
        return False
    try:
        return secrets.compare_digest(provided, expected)
    except (TypeError, ValueError):
        return False
