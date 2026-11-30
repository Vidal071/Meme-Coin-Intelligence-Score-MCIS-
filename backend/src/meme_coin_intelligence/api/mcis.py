"""Read-only current MCIS ranking and signal output."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from meme_coin_intelligence.analytics.backtest import (
    BacktestConfig,
    BacktestObservation,
    run_backtest,
)
from meme_coin_intelligence.analytics.evaluations import persist_evaluations
from meme_coin_intelligence.analytics.execution_costs import estimate_round_trip_cost
from meme_coin_intelligence.analytics.service import current_rankings
from meme_coin_intelligence.api.operations import admin_authorized
from meme_coin_intelligence.db.models import (
    ExecutionCostCheck,
    MCISEvaluation,
    Pair,
    Token,
    TokenPrimaryPair,
    TokenSnapshot,
)

router = APIRouter(prefix="/api/v1/mcis", tags=["mcis"])


class BacktestRequest(BaseModel):
    sol_usd_price: Decimal = Field(gt=0)
    horizon_minutes: int = Field(default=15, ge=1, le=1440)
    max_exit_delay_minutes: int = Field(default=5, ge=0, le=1440)
    fee_bps_per_side: Decimal = Field(ge=0, le=10000)
    slippage_bps_per_side: Decimal = Field(ge=0, lt=10000)


def backtest_safe_decision(
    decision: str, risk_status: str, data_quality: str,
    score: int | None, components: dict | None,
) -> str:
    """Old or malformed evaluations cannot turn UNKNOWN evidence into a backtest BUY."""
    if decision != "BUY":
        return decision
    if (
        risk_status != "PASS" or data_quality != "COMPLETE"
        or score is None or score < 85 or not isinstance(components, dict)
        or components.get("security") != 20
    ):
        return "WATCH"
    return "BUY"


class ExecutionCostRequest(BaseModel):
    snapshot_id: UUID
    quote_observed_at: datetime
    sol_usd_price: Decimal = Field(gt=0)
    buy_size_sol: Decimal = Field(gt=0, le=Decimal("0.05"))
    buy_quote_tokens: Decimal = Field(gt=0)
    sell_quote_sol: Decimal = Field(gt=0)
    fee_bps_per_side: Decimal = Field(ge=0, le=10000)
    network_cost_sol_per_side: Decimal = Field(ge=0, le=Decimal("0.05"))
    maximum_allowed_bps: Decimal = Field(ge=0, le=10000)


@router.get("/rankings")
def mcis_rankings(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict:
    """Return latest Solana scores plus BUY/WATCH/REJECT decisions."""
    with Session(request.app.state.engine) as session:
        items = current_rankings(
            session,
            max_age_seconds=request.app.state.settings.snapshot_max_age_seconds,
            limit=limit,
        )
    return {
        "score_version": "mcis-hybrid-v2",
        "count": len(items),
        "items": items,
        "note": (
            "Scores require complete holder, security, and market features; "
            "missing evidence stays UNKNOWN."
        ),
    }


@router.post("/evaluate")
def evaluate_current_mcis(
    request: Request,
    x_admin_key: Annotated[str | None, Header()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict:
    """Persist one auditable MCIS evaluation for each currently ranked token."""
    if not admin_authorized(request.app.state.settings.admin_api_key, x_admin_key):
        raise HTTPException(status_code=401, detail="unauthorized")
    return persist_evaluations(
        request.app.state.engine,
        max_age_seconds=request.app.state.settings.snapshot_max_age_seconds,
        limit=limit,
    )


@router.post("/backtest")
def run_mcis_backtest(
    payload: BacktestRequest,
    request: Request,
    x_admin_key: Annotated[str | None, Header()] = None,
) -> dict:
    """Backtest persisted point-in-time evaluations with explicit cost inputs."""
    if not admin_authorized(request.app.state.settings.admin_api_key, x_admin_key):
        raise HTTPException(status_code=401, detail="unauthorized")
    latest = select(
        MCISEvaluation.token_id.label("token_id"),
        MCISEvaluation.snapshot_id.label("snapshot_id"),
        MCISEvaluation.score_version.label("score_version"),
        MCISEvaluation.decision.label("decision"),
        MCISEvaluation.risk_status.label("risk_status"),
        MCISEvaluation.data_quality.label("data_quality"),
        MCISEvaluation.score.label("score"),
        MCISEvaluation.components.label("components"),
        MCISEvaluation.evaluated_at.label("evaluated_at"),
        func.row_number()
        .over(
            partition_by=(MCISEvaluation.snapshot_id, MCISEvaluation.score_version),
            order_by=MCISEvaluation.evaluated_at.desc(),
        )
        .label("rn"),
    ).subquery()
    with Session(request.app.state.engine) as session:
        evaluations = session.execute(
            select(
                Token.address,
                Pair.pair_address,
                latest.c.evaluated_at,
                latest.c.decision,
                latest.c.risk_status,
                latest.c.data_quality,
                latest.c.score,
                latest.c.components,
            )
            .select_from(latest)
            .join(Token, Token.id == latest.c.token_id)
            .join(TokenSnapshot, TokenSnapshot.id == latest.c.snapshot_id)
            .join(Pair, Pair.id == TokenSnapshot.pair_id)
            .where(
                latest.c.rn == 1,
                latest.c.score_version == "mcis-hybrid-v2",
                Token.chain == "solana",
            )
            .order_by(Token.address, Pair.pair_address, latest.c.evaluated_at)
        ).all()
        market_rows = session.execute(
            select(
                Token.address,
                Pair.pair_address,
                TokenSnapshot.captured_at,
                TokenSnapshot.price,
            )
            .join(Token, Token.id == TokenSnapshot.token_id)
            .join(Pair, Pair.id == TokenSnapshot.pair_id)
            .join(
                TokenPrimaryPair,
                (TokenPrimaryPair.token_id == TokenSnapshot.token_id)
                & (TokenPrimaryPair.collection_id == TokenSnapshot.collection_id)
                & (TokenPrimaryPair.pair_id == TokenSnapshot.pair_id),
            )
            .where(Token.chain == "solana", TokenPrimaryPair.status == "selected")
            .order_by(Token.address, Pair.pair_address, TokenSnapshot.captured_at)
        ).all()
    grouped_market: dict[tuple[str, str], list[tuple]] = {}
    for address, pair_address, captured_at, price in market_rows:
        grouped_market.setdefault((address, pair_address), []).append((captured_at, price))
    grouped_evaluations: dict[tuple[str, str], list[tuple]] = {}
    for (
        address, pair_address, evaluated_at, decision, risk, quality, score, components
    ) in evaluations:
        safe_decision = backtest_safe_decision(decision, risk, quality, score, components)
        grouped_evaluations.setdefault((address, pair_address), []).append(
            (evaluated_at, safe_decision)
        )
    observations: list[BacktestObservation] = []
    for (address, pair_address), snapshots in grouped_market.items():
        evals = grouped_evaluations.get((address, pair_address), [])
        latest_eval = None
        index = 0
        for captured_at, price in snapshots:
            while index < len(evals) and evals[index][0] < captured_at:
                latest_eval = evals[index]
                index += 1
            signal = "WATCH"
            if latest_eval is not None:
                evaluated_at, decision = latest_eval
                if captured_at - evaluated_at <= timedelta(
                    seconds=request.app.state.settings.snapshot_max_age_seconds
                ):
                    signal = decision
            observations.append(
                BacktestObservation(address, captured_at, price, signal, pair_address)
            )
    for (address, pair_address), evals in grouped_evaluations.items():
        snapshots = grouped_market.get((address, pair_address), [])
        for evaluated_at, decision in evals:
            if decision == "BUY" and not any(
                captured_at > evaluated_at for captured_at, _ in snapshots
            ):
                observations.append(
                    BacktestObservation(address, evaluated_at, None, decision, pair_address)
                )
    result = run_backtest(
        observations,
        BacktestConfig(
            sol_usd_price=payload.sol_usd_price,
            horizon=timedelta(minutes=payload.horizon_minutes),
            max_exit_delay=timedelta(minutes=payload.max_exit_delay_minutes),
            fee_bps_per_side=payload.fee_bps_per_side,
            slippage_bps_per_side=payload.slippage_bps_per_side,
        ),
    )
    return {
        "trade_count": len(result.trades),
        "skipped": result.skipped,
        "skipped_reasons": {
            "invalid_or_missing_entry_price": result.skipped_invalid_entry,
            "missing_exit_in_window": result.skipped_missing_exit,
            "insufficient_capital": result.skipped_no_capital,
        },
        "ignored_while_position_open": result.ignored_while_open,
        "max_realized_drawdown_pct": str(result.max_realized_drawdown_pct),
        "initial_capital_usd": str(result.initial_capital_usd),
        "net_pnl_usd": str(result.net_pnl_usd),
        "return_pct": str(result.return_pct),
        "win_rate_pct": str(result.win_rate_pct),
        "assumptions": {
            "initial_capital_sol": "0.05",
            "maximum_position_sol": "0.05",
            "sol_usd_price": str(payload.sol_usd_price),
            "horizon_minutes": payload.horizon_minutes,
            "max_exit_delay_minutes": payload.max_exit_delay_minutes,
            "fee_bps_per_side": str(payload.fee_bps_per_side),
            "slippage_bps_per_side": str(payload.slippage_bps_per_side),
            "model_version": "mcis-hybrid-v2",
        },
        "trades": [
            {
                "token_address": trade.token_address,
                "pair_address": trade.pair_address,
                "entry_at": trade.entry_at.isoformat(),
                "exit_at": trade.exit_at.isoformat(),
                "entry_price_usd": str(trade.entry_price_usd),
                "exit_price_usd": str(trade.exit_price_usd),
                "fees_usd": str(trade.fees_usd),
                "slippage_usd": str(trade.slippage_usd),
                "net_pnl_usd": str(trade.net_pnl_usd),
                "net_return_pct": str(trade.net_return_pct),
            }
            for trade in result.trades
        ],
    }


@router.post("/execution-cost-check")
def check_execution_cost(
    payload: ExecutionCostRequest,
    request: Request,
    x_admin_key: Annotated[str | None, Header()] = None,
) -> dict:
    """Estimate manual Axiom quote friction; this never sends or authorizes a trade."""
    if not admin_authorized(request.app.state.settings.admin_api_key, x_admin_key):
        raise HTTPException(status_code=401, detail="unauthorized")
    now = datetime.now(UTC)
    quote_at = payload.quote_observed_at
    if quote_at.tzinfo is None or quote_at.utcoffset() is None:
        raise HTTPException(status_code=422, detail="quote_observed_at_must_include_timezone")
    quote_age = now - quote_at.astimezone(UTC)
    if quote_age < timedelta(seconds=-5) or quote_age > timedelta(seconds=60):
        raise HTTPException(status_code=422, detail="quote_must_be_within_last_60_seconds")
    with Session(request.app.state.engine) as session:
        snapshot = session.get(TokenSnapshot, payload.snapshot_id)
        if snapshot is None:
            raise HTTPException(status_code=404, detail="snapshot_not_found")
        if snapshot.price is None or snapshot.price <= 0:
            raise HTTPException(status_code=409, detail="snapshot_reference_price_unavailable")
        if snapshot.captured_at > quote_at.astimezone(UTC):
            raise HTTPException(status_code=422, detail="quote_predates_reference_snapshot")
        if now - snapshot.captured_at > timedelta(
            seconds=request.app.state.settings.snapshot_max_age_seconds
        ):
            raise HTTPException(status_code=409, detail="reference_snapshot_is_stale")
        estimate = estimate_round_trip_cost(
            reference_price_usd=snapshot.price,
            sol_usd_price=payload.sol_usd_price,
            buy_size_sol=payload.buy_size_sol,
            buy_quote_tokens=payload.buy_quote_tokens,
            sell_quote_sol=payload.sell_quote_sol,
            fee_bps_per_side=payload.fee_bps_per_side,
            network_cost_sol_per_side=payload.network_cost_sol_per_side,
            maximum_allowed_bps=payload.maximum_allowed_bps,
        )
        evidence = ExecutionCostCheck(
            token_id=snapshot.token_id,
            snapshot_id=snapshot.id,
            source="axiom_manual",
            quote_observed_at=quote_at.astimezone(UTC),
            checked_at=now,
            reference_price_usd=snapshot.price,
            sol_usd_price=payload.sol_usd_price,
            buy_size_sol=payload.buy_size_sol,
            buy_quote_tokens=payload.buy_quote_tokens,
            sell_quote_sol=payload.sell_quote_sol,
            fee_bps_per_side=payload.fee_bps_per_side,
            network_cost_sol_per_side=payload.network_cost_sol_per_side,
            maximum_allowed_bps=payload.maximum_allowed_bps,
            buy_price_impact_bps=estimate.buy_price_impact_bps,
            sell_price_impact_bps=estimate.sell_price_impact_bps,
            round_trip_fee_bps=estimate.round_trip_fee_bps,
            round_trip_network_cost_bps=estimate.round_trip_network_cost_bps,
            estimated_round_trip_cost_bps=estimate.estimated_round_trip_cost_bps,
            passed=estimate.passed,
        )
        session.add(evidence)
        session.flush()
        check_id = evidence.id
        token_id = evidence.token_id
        session.commit()
    return {
        "check_id": str(check_id),
        "snapshot_id": str(payload.snapshot_id),
        "token_id": str(token_id),
        "quote_observed_at": quote_at.isoformat(),
        "checked_at": now.isoformat(),
        **estimate.as_dict(),
        "quote_source": "axiom_manual",
        "note": (
            "Informational estimate only. Passing the supplied limit does not produce a BUY "
            "signal or authorize a paper/live trade."
        ),
    }
