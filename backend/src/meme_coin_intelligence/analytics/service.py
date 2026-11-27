"""Compute live MCIS output from stored Solana snapshots."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from meme_coin_intelligence.analytics.mcis import MCISInput, evaluate_mcis
from meme_coin_intelligence.analytics.ranking import RankedEvaluation, rank_evaluations
from meme_coin_intelligence.db.models import (
    Pair,
    SnapshotMetric,
    Token,
    TokenPrimaryPair,
    TokenSnapshot,
)


def current_rankings(
    session: Session,
    *,
    now: datetime | None = None,
    max_age_seconds: int = 900,
    limit: int = 100,
) -> list[dict]:
    """Return latest primary-pair evaluation per Solana token.

    Holder and independent security evidence are not currently collected by the
    project. They are deliberately UNKNOWN, so this endpoint cannot emit BUY.
    """
    moment = now or datetime.now(UTC)
    primary_ranked = (
        select(
            TokenPrimaryPair.token_id.label("token_id"),
            TokenPrimaryPair.collection_id.label("collection_id"),
            TokenPrimaryPair.pair_id.label("pair_id"),
            TokenPrimaryPair.status.label("status"),
            func.row_number()
            .over(
                partition_by=TokenPrimaryPair.token_id,
                order_by=TokenPrimaryPair.recorded_at.desc(),
            )
            .label("rn"),
        )
        .where(TokenPrimaryPair.pair_id.is_not(None))
        .subquery()
    )
    snapshot_ranked = (
        select(
            TokenSnapshot.id.label("snapshot_id"),
            TokenSnapshot.token_id.label("token_id"),
            TokenSnapshot.pair_id.label("pair_id"),
            TokenSnapshot.captured_at.label("captured_at"),
            TokenSnapshot.price.label("price"),
            TokenSnapshot.liquidity.label("liquidity"),
            TokenSnapshot.collection_id.label("collection_id"),
            func.row_number()
            .over(
                partition_by=TokenSnapshot.token_id,
                order_by=TokenSnapshot.captured_at.desc(),
            )
            .label("rn"),
        )
        .join(
            primary_ranked,
            (primary_ranked.c.token_id == TokenSnapshot.token_id)
            & (primary_ranked.c.collection_id == TokenSnapshot.collection_id)
            & (primary_ranked.c.pair_id == TokenSnapshot.pair_id),
        )
        .where(primary_ranked.c.rn == 1, primary_ranked.c.status == "selected")
        .subquery()
    )
    rows = session.execute(
        select(
            Token.address,
            Pair.pair_address,
            snapshot_ranked.c.snapshot_id,
            snapshot_ranked.c.token_id,
            snapshot_ranked.c.pair_id,
            snapshot_ranked.c.captured_at,
            snapshot_ranked.c.price,
            snapshot_ranked.c.liquidity,
        )
        .join(snapshot_ranked, snapshot_ranked.c.token_id == Token.id)
        .join(Pair, Pair.id == snapshot_ranked.c.pair_id)
        .where(Token.chain == "solana", snapshot_ranked.c.rn == 1)
        .order_by(snapshot_ranked.c.captured_at.desc())
        .limit(max(limit * 3, limit))
    ).all()
    history_keys = {(row[3], row[4]) for row in rows}
    history_rows = []
    if history_keys:
        history_rows = session.execute(
            select(
                TokenSnapshot.id,
                TokenSnapshot.token_id,
                TokenSnapshot.pair_id,
                TokenSnapshot.captured_at,
            )
            .where(tuple_(TokenSnapshot.token_id, TokenSnapshot.pair_id).in_(history_keys))
            .order_by(TokenSnapshot.captured_at.desc())
        ).all()
    history: dict[tuple, list[tuple]] = {}
    for prior_id, token_id, pair_id, prior_at in history_rows:
        history.setdefault((token_id, pair_id), []).append((prior_id, prior_at))
    prior_ids = {}
    for row in rows:
        snapshot_id, token_id, pair_id, captured_at = row[2], row[3], row[4], row[5]
        prior_ids[snapshot_id] = next(
            (
                prior_id
                for prior_id, prior_at in history[(token_id, pair_id)]
                if prior_at < captured_at
            ),
            None,
        )
    metric_ids = {
        snapshot_id for snapshot_id in [*prior_ids, *prior_ids.values()] if snapshot_id is not None
    }
    metric_rows = (
        session.scalars(
            select(SnapshotMetric).where(SnapshotMetric.snapshot_id.in_(metric_ids))
        ).all()
        if metric_ids
        else []
    )
    metric_by_snapshot = {(metric.snapshot_id, metric.window): metric for metric in metric_rows}
    results: list[tuple] = []
    for (
        address,
        pair_address,
        snapshot_id,
        token_id,
        _pair_id,
        captured_at,
        price,
        liquidity,
    ) in rows:
        previous_id = prior_ids[snapshot_id]
        current = metric_by_snapshot.get((snapshot_id, "5m"))
        previous = metric_by_snapshot.get((previous_id, "5m")) if previous_id else None
        age = moment - captured_at
        is_fresh = timedelta(0) <= age <= timedelta(seconds=max_age_seconds)
        evaluation = evaluate_mcis(
            MCISInput(
                price_usd=price,
                liquidity_usd=liquidity,
                volume_5m_usd=current.volume if current else None,
                previous_volume_5m_usd=previous.volume if previous else None,
                buys_5m=current.buys if current else None,
                sells_5m=current.sells if current else None,
                market_fresh=is_fresh,
                valid_token_and_pair=True,
                # The collector does not yet ingest holder scans or candle structure.
                price_action_points=None,
            )
        )
        results.append(
            (address, pair_address, captured_at, price, token_id, snapshot_id, current, evaluation)
        )
    ranked = rank_evaluations(
        [RankedEvaluation(address, result) for address, _, _, _, _, _, _, result in results]
    )
    by_address = {
        address: (pair, captured, price, token_id, snapshot_id)
        for address, pair, captured, price, token_id, snapshot_id, _, _ in results
    }
    by_address_result = {address: result for address, _, _, _, _, _, _, result in results}
    return [
        {
            "rank": index,
            "chain": "solana",
            "token_address": item.token_address,
            "pair_address": by_address[item.token_address][0],
            "token_id": str(by_address[item.token_address][3]),
            "snapshot_id": str(by_address[item.token_address][4]),
            "captured_at": by_address[item.token_address][1].isoformat(),
            "price_usd": _decimal(by_address[item.token_address][2]),
            "score": by_address_result[item.token_address].score,
            "signal": by_address_result[item.token_address].decision,
            "risk_status": by_address_result[item.token_address].risk_status,
            "score_version": by_address_result[item.token_address].score_version,
            "components": by_address_result[item.token_address].components,
            "data_quality": by_address_result[item.token_address].data_quality,
            "reasons": list(by_address_result[item.token_address].reasons),
            "warnings": list(by_address_result[item.token_address].warnings),
        }
        for index, item in enumerate(ranked[:limit], start=1)
    ]


def _decimal(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None
