"""Admin-protected paper ledger endpoints; no wallet or order integration."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from meme_coin_intelligence.api.operations import admin_authorized
from meme_coin_intelligence.db.models import (
    MCISEvaluation,
    PaperTrade,
    PaperTradeEvent,
    TokenSnapshot,
)
from meme_coin_intelligence.paper_trading.ledger import PaperPosition, close_paper_position

router = APIRouter(prefix="/api/v1/paper-trading", tags=["paper-trading"])


class OpenRequest(BaseModel):
    evaluation_id: UUID
    entry_snapshot_id: UUID
    sol_usd_price: Decimal = Field(gt=0)
    size_sol: Decimal = Field(default=Decimal("0.05"), gt=0, le=Decimal("0.05"))
    fee_bps_per_side: Decimal = Field(ge=0, le=10000)


class CloseRequest(BaseModel):
    exit_snapshot_id: UUID


@router.get("")
def paper_trades(
    request: Request,
    x_admin_key: Annotated[str | None, Header()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict:
    _authorize(request, x_admin_key)
    with Session(request.app.state.engine) as session:
        trades = list(
            session.scalars(select(PaperTrade).order_by(PaperTrade.opened_at.desc()).limit(limit))
        )
        count = session.scalar(select(func.count()).select_from(PaperTrade)) or 0
        open_count = (
            session.scalar(
                select(func.count()).select_from(PaperTrade).where(PaperTrade.status == "OPEN")
            )
            or 0
        )
        closed_count, total_pnl, wins = session.execute(
            select(
                func.count(PaperTrade.id),
                func.coalesce(func.sum(PaperTrade.net_pnl_usd), 0),
                func.coalesce(func.sum(case((PaperTrade.net_pnl_usd > 0, 1), else_=0)), 0),
            ).where(PaperTrade.status == "CLOSED")
        ).one()
    values = [_trade_dict(trade) for trade in trades]
    closed = [trade for trade in trades if trade.status == "CLOSED"]
    pnl = sum((trade.net_pnl_usd or Decimal(0) for trade in closed), Decimal(0))
    return {
        "count": count,
        "open_positions": open_count,
        "closed_trades_in_page": len(closed),
        "net_pnl_usd_in_page": str(pnl),
        "closed_trade_count": closed_count,
        "total_net_pnl_usd": str(total_pnl),
        "win_rate_pct": str(Decimal(wins) / Decimal(closed_count) * 100) if closed_count else "0",
        "items": values,
    }


@router.post("/open", status_code=201)
def open_trade(
    payload: OpenRequest,
    request: Request,
    x_admin_key: Annotated[str | None, Header()] = None,
) -> dict:
    _authorize(request, x_admin_key)
    now = datetime.now(UTC)
    with Session(request.app.state.engine) as session:
        evaluation = session.get(MCISEvaluation, payload.evaluation_id)
        if evaluation is None:
            raise HTTPException(status_code=404, detail="evaluation_not_found")
        if (
            evaluation.decision != "BUY"
            or evaluation.score is None
            or evaluation.score < 85
            or evaluation.risk_status != "PASS"
            or evaluation.data_quality != "COMPLETE"
        ):
            raise HTTPException(status_code=409, detail="evaluation_not_eligible_for_paper_entry")
        signal_snapshot = session.get(TokenSnapshot, evaluation.snapshot_id)
        snapshot = session.get(TokenSnapshot, payload.entry_snapshot_id)
        if (
            snapshot is None
            or signal_snapshot is None
            or snapshot.token_id != evaluation.token_id
            or snapshot.pair_id != signal_snapshot.pair_id
            or snapshot.captured_at <= evaluation.evaluated_at
        ):
            raise HTTPException(status_code=409, detail="entry_snapshot_must_follow_signal")
        if snapshot.price is None or snapshot.price <= 0:
            raise HTTPException(status_code=409, detail="entry_snapshot_price_unavailable")
        max_age = request.app.state.settings.snapshot_max_age_seconds
        if snapshot.captured_at > now or now - snapshot.captured_at > timedelta(seconds=max_age):
            raise HTTPException(status_code=409, detail="entry_snapshot_stale")
        open_count = (
            session.scalar(
                select(func.count()).select_from(PaperTrade).where(PaperTrade.status == "OPEN")
            )
            or 0
        )
        if open_count:
            raise HTTPException(status_code=409, detail="paper_account_already_has_open_position")
        trade = PaperTrade(
            token_id=evaluation.token_id,
            evaluation_id=evaluation.id,
            entry_snapshot_id=snapshot.id,
            status="OPEN",
            size_sol=payload.size_sol,
            sol_usd_price=payload.sol_usd_price,
            fee_bps_per_side=payload.fee_bps_per_side,
            entry_price_usd=snapshot.price,
            opened_at=now,
        )
        session.add(trade)
        session.flush()
        session.add(
            PaperTradeEvent(
                trade_id=trade.id,
                event_type="OPENED",
                recorded_at=now,
                details={
                    "evaluation_id": str(evaluation.id),
                    "entry_snapshot_id": str(snapshot.id),
                    "entry_price_usd": str(snapshot.price),
                    "size_sol": str(payload.size_sol),
                    "sol_usd_price": str(payload.sol_usd_price),
                    "fee_bps_per_side": str(payload.fee_bps_per_side),
                    "simulated_only": True,
                },
            )
        )
        session.commit()
        return _trade_dict(trade)


@router.post("/{trade_id}/close")
def close_trade(
    trade_id: UUID,
    payload: CloseRequest,
    request: Request,
    x_admin_key: Annotated[str | None, Header()] = None,
) -> dict:
    _authorize(request, x_admin_key)
    with Session(request.app.state.engine) as session:
        trade = session.get(PaperTrade, trade_id)
        if trade is None:
            raise HTTPException(status_code=404, detail="paper_trade_not_found")
        if trade.status != "OPEN":
            raise HTTPException(status_code=409, detail="paper_trade_already_closed")
        snapshot = session.get(TokenSnapshot, payload.exit_snapshot_id)
        entry_snapshot = session.get(TokenSnapshot, trade.entry_snapshot_id)
        if (
            snapshot is None
            or entry_snapshot is None
            or snapshot.token_id != trade.token_id
            or snapshot.pair_id != entry_snapshot.pair_id
        ):
            raise HTTPException(status_code=404, detail="exit_snapshot_not_found_for_token")
        now = datetime.now(UTC)
        max_age = request.app.state.settings.snapshot_max_age_seconds
        if (
            snapshot.captured_at <= trade.opened_at
            or snapshot.captured_at > now
            or now - snapshot.captured_at > timedelta(seconds=max_age)
            or snapshot.price is None
            or snapshot.price <= 0
        ):
            raise HTTPException(
                status_code=409, detail="exit_snapshot_must_be_later_with_valid_price"
            )
        position = PaperPosition(
            trade.id,
            str(trade.token_id),
            str(trade.evaluation_id),
            trade.opened_at,
            trade.entry_price_usd,
            trade.size_sol,
            trade.sol_usd_price,
            trade.fee_bps_per_side,
        )
        closed = close_paper_position(
            position,
            exit_price_usd=snapshot.price,
            closed_at=snapshot.captured_at,
        )
        trade.status = "CLOSED"
        trade.exit_snapshot_id = snapshot.id
        trade.exit_price_usd = closed.exit_price_usd
        trade.closed_at = closed.closed_at
        trade.fees_usd = closed.fees_usd
        trade.net_pnl_usd = closed.net_pnl_usd
        session.add(
            PaperTradeEvent(
                trade_id=trade.id,
                event_type="CLOSED",
                recorded_at=closed.closed_at,
                details={
                    "exit_snapshot_id": str(snapshot.id),
                    "exit_price_usd": str(snapshot.price),
                    "fees_usd": str(closed.fees_usd),
                    "net_pnl_usd": str(closed.net_pnl_usd),
                    "net_return_pct": str(closed.net_return_pct),
                    "simulated_only": True,
                },
            )
        )
        session.commit()
        return _trade_dict(trade)


def _authorize(request: Request, provided: str | None) -> None:
    if not admin_authorized(request.app.state.settings.admin_api_key, provided):
        raise HTTPException(status_code=401, detail="unauthorized")


def _trade_dict(trade: PaperTrade) -> dict:
    return {
        "trade_id": str(trade.id),
        "token_id": str(trade.token_id),
        "evaluation_id": str(trade.evaluation_id),
        "status": trade.status,
        "size_sol": str(trade.size_sol),
        "entry_price_usd": str(trade.entry_price_usd),
        "exit_price_usd": str(trade.exit_price_usd) if trade.exit_price_usd is not None else None,
        "opened_at": trade.opened_at.isoformat(),
        "closed_at": trade.closed_at.isoformat() if trade.closed_at else None,
        "fees_usd": str(trade.fees_usd) if trade.fees_usd is not None else None,
        "net_pnl_usd": str(trade.net_pnl_usd) if trade.net_pnl_usd is not None else None,
    }
