"""Read-only, point-in-time research rows from the collector database."""

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import and_, select, true
from sqlalchemy.orm import Session

from meme_coin_intelligence.db.models import (
    ExecutionCostCheck,
    MCISEvaluation,
    Pair,
    SnapshotMetric,
    Token,
    TokenPrimaryPair,
    TokenSnapshot,
)
from meme_coin_intelligence.research.strategy_search import ResearchRow


def research_query(since: datetime, until: datetime):
    """Consider only evidence available within 60s of a new market observation."""
    market = TokenSnapshot
    deadline = market.available_at + timedelta(seconds=60)
    evaluation = (
        select(MCISEvaluation.evaluated_at, MCISEvaluation.risk_status,
               MCISEvaluation.data_quality, MCISEvaluation.components)
        .where(
            MCISEvaluation.snapshot_id == market.id,
            MCISEvaluation.score_version == "mcis-hybrid-v2",
            MCISEvaluation.evaluated_at >= market.available_at,
            MCISEvaluation.evaluated_at <= deadline,
        )
        .order_by(MCISEvaluation.evaluated_at.desc(), MCISEvaluation.id.desc())
        .limit(1)
        .lateral("evaluation_asof")
    )
    quote = (
        select(ExecutionCostCheck.checked_at, ExecutionCostCheck.passed)
        .where(
            ExecutionCostCheck.snapshot_id == market.id,
            ExecutionCostCheck.buy_size_sol == Decimal("0.05"),
            ExecutionCostCheck.quote_observed_at >= market.available_at,
            ExecutionCostCheck.checked_at >= ExecutionCostCheck.quote_observed_at,
            ExecutionCostCheck.checked_at <= deadline,
        )
        .order_by(ExecutionCostCheck.checked_at.desc(), ExecutionCostCheck.id.desc())
        .limit(1)
        .lateral("quote_asof")
    )
    return (
        select(
            Token.address.label("token_address"),
            Pair.pair_address,
            market.available_at.label("observed_at"),
            market.price.label("price_usd"),
            market.liquidity.label("liquidity_usd"),
            SnapshotMetric.volume.label("volume_5m_usd"),
            SnapshotMetric.buys.label("buys_5m"),
            SnapshotMetric.sells.label("sells_5m"),
            evaluation.c.evaluated_at,
            evaluation.c.risk_status,
            evaluation.c.data_quality,
            evaluation.c.components,
            quote.c.checked_at,
            quote.c.passed,
        )
        .select_from(market)
        .join(Token, Token.id == market.token_id)
        .join(Pair, Pair.id == market.pair_id)
        .join(
            TokenPrimaryPair,
            and_(
                TokenPrimaryPair.token_id == market.token_id,
                TokenPrimaryPair.pair_id == market.pair_id,
                TokenPrimaryPair.collection_id == market.collection_id,
                TokenPrimaryPair.status == "selected",
            ),
        )
        .outerjoin(
            SnapshotMetric,
            and_(
                SnapshotMetric.snapshot_id == market.id,
                SnapshotMetric.window == "5m",
            ),
        )
        .outerjoin(evaluation, true())
        .outerjoin(quote, true())
        .where(Token.chain == "solana", market.available_at >= since, market.available_at < until)
        .order_by(market.available_at, Token.address, Pair.pair_address)
    )


def fetch_research_rows(session: Session, since: datetime, until: datetime) -> list[ResearchRow]:
    rows = []
    for row in session.execute(research_query(since, until)).mappings():
        security_pass = (
            True
            if row["risk_status"] == "PASS" and row["data_quality"] == "COMPLETE"
            and isinstance(row["components"], dict)
            and row["components"].get("security") == 20
            else False
            if row["risk_status"] == "REJECT"
            else None
        )
        cost_pass = row["passed"]
        ready_at = (
            max(row["observed_at"], row["evaluated_at"], row["checked_at"])
            if security_pass is True and cost_pass is True
            else None
        )
        rows.append(
            ResearchRow(
                row["token_address"],
                row["pair_address"],
                row["observed_at"],
                row["price_usd"],
                row["liquidity_usd"],
                row["volume_5m_usd"],
                row["buys_5m"],
                row["sells_5m"],
                security_pass,
                cost_pass,
                ready_at,
            )
        )
    return rows
