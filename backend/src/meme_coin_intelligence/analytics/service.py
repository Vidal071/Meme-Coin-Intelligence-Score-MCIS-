"""Compute live MCIS output from stored Solana snapshots."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from meme_coin_intelligence.analytics.candles import (
    MinuteCandle,
    PriceStructure,
    evaluate_price_structure,
)
from meme_coin_intelligence.analytics.mcis import MCISInput, evaluate_mcis
from meme_coin_intelligence.analytics.ranking import RankedEvaluation, rank_evaluations
from meme_coin_intelligence.db.models import (
    CollectionRun,
    ExecutionCostCheck,
    MarketCandle,
    Pair,
    SnapshotMetric,
    Token,
    TokenPrimaryPair,
    TokenSecuritySnapshot,
    TokenSnapshot,
)


def current_rankings(
    session: Session,
    *,
    now: datetime | None = None,
    max_age_seconds: int = 900,
    limit: int = 100,
    collection_id: UUID | None = None,
) -> list[dict]:
    """Return latest primary-pair evaluation per Solana token.

    External evidence is exposed separately and is not yet used in MCIS scoring.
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
        .where(
            snapshot_ranked.c.collection_id == collection_id
            if collection_id is not None
            else True
        )
        .order_by(snapshot_ranked.c.captured_at.desc())
        .limit(max(limit * 3, limit))
    ).all()
    pair_vaults = _pair_vault_evidence(
        session, [row[2] for row in rows], moment=moment, max_age_seconds=max_age_seconds
    )
    holder_evidence = _latest_holder_evidence(
        session,
        [row[3] for row in rows],
        moment=moment,
        max_age_seconds=max_age_seconds,
    )
    rugcheck_evidence = _latest_rugcheck_evidence(
        session,
        [row[3] for row in rows],
        moment=moment,
        max_age_seconds=max_age_seconds,
    )
    authority_evidence = _latest_authority_evidence(
        session,
        [row[3] for row in rows],
        moment=moment,
        max_age_seconds=max_age_seconds,
    )
    price_structures = _latest_price_structures(
        session,
        [row[4] for row in rows],
        moment=moment,
        max_age_seconds=max_age_seconds,
    )
    execution_cost_checks = _latest_execution_cost_checks(
        session,
        [row[2] for row in rows],
        moment=moment,
    )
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
        mint_authorities = authority_evidence.get(token_id)
        price_structure = price_structures.get(_pair_id)
        execution_cost_check = execution_cost_checks.get(snapshot_id)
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
                mint_authority_revoked=_authority_revoked(
                    mint_authorities, "mint_authority_revoked"
                ),
                freeze_authority_revoked=_authority_revoked(
                    mint_authorities, "freeze_authority_revoked"
                ),
                token_extensions_reviewed=_token_extensions_reviewed(mint_authorities),
                entry_confirmed=price_structure.entry_confirmed if price_structure else False,
                execution_costs_ok=execution_cost_check.passed if execution_cost_check else None,
                # Holder data is exposed separately until LP/burn/escrow exclusions are defined.
                price_action_points=price_structure.points if price_structure else None,
            )
        )
        results.append(
            (
                address,
                pair_address,
                captured_at,
                price,
                token_id,
                snapshot_id,
                current,
                evaluation,
                _pair_id,
            )
        )
    ranked = rank_evaluations(
        [RankedEvaluation(address, result) for address, _, _, _, _, _, _, result, _ in results]
    )
    by_address = {
        address: (pair, captured, price, token_id, snapshot_id)
        for address, pair, captured, price, token_id, snapshot_id, _, _, _ in results
    }
    by_address_result = {
        address: result for address, _, _, _, _, _, _, result, _ in results
    }
    by_address_holder = {
        address: holder_evidence.get(token_id)
        for address, _, _, _, token_id, _, _, _, _ in results
    }
    by_address_rugcheck = {
        address: rugcheck_evidence.get(token_id)
        for address, _, _, _, token_id, _, _, _, _ in results
    }
    by_address_authority = {
        address: authority_evidence.get(token_id)
        for address, _, _, _, token_id, _, _, _, _ in results
    }
    by_address_structure = {
        address: price_structures.get(pair_id)
        for address, _, _, _, _, _, _, _, pair_id in results
    }
    by_address_execution_cost = {
        address: execution_cost_checks.get(snapshot_id)
        for address, _, _, _, _, snapshot_id, _, _, _ in results
    }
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
            "security_input_blockers": _security_input_blockers(
                by_address_holder[item.token_address],
                by_address_rugcheck[item.token_address],
                pair_vaults.get(by_address[item.token_address][4]),
            ),
            "liquidity_pair_evidence": pair_vaults.get(by_address[item.token_address][4]),
            "holder_evidence": by_address_holder[item.token_address],
            "rugcheck_evidence": by_address_rugcheck[item.token_address],
            "authority_evidence": by_address_authority[item.token_address],
            "price_action_evidence": _structure_dict(by_address_structure[item.token_address]),
            "execution_cost_evidence": _execution_cost_dict(
                by_address_execution_cost[item.token_address]
            ),
            "data_quality": by_address_result[item.token_address].data_quality,
            "reasons": list(by_address_result[item.token_address].reasons),
            "warnings": list(by_address_result[item.token_address].warnings),
        }
        for index, item in enumerate(ranked[:limit], start=1)
    ]


def _pair_vault_evidence(session: Session, snapshot_ids: list, *, moment, max_age_seconds):
    """Read vault proof only for the selected snapshot's token, pair, and collection."""
    if not snapshot_ids:
        return {}
    vault = TokenSecuritySnapshot.normalized_evidence["pool_vault"]
    matches = session.execute(
        select(TokenSnapshot.id, TokenSecuritySnapshot)
        .select_from(TokenSnapshot)
        .join(Token, Token.id == TokenSnapshot.token_id)
        .join(Pair, Pair.id == TokenSnapshot.pair_id)
        .join(
            TokenSecuritySnapshot,
            (TokenSecuritySnapshot.token_id == TokenSnapshot.token_id)
            & (TokenSecuritySnapshot.collection_id == TokenSnapshot.collection_id),
        )
        .where(
            TokenSnapshot.id.in_(snapshot_ids),
            TokenSecuritySnapshot.provider == "pumpswap_vault",
            TokenSecuritySnapshot.captured_at.between(
                moment - timedelta(seconds=max_age_seconds), moment
            ),
            vault["pool"].astext == Pair.pair_address,
            vault["mint"].astext == Token.address,
        )
    ).all()
    result = {}
    for snapshot_id, evidence in matches:
        proof = evidence.normalized_evidence["pool_vault"]
        if not isinstance(proof.get("vault"), str) or _nonnegative_int(proof.get("slot")) is None:
            continue
        result[snapshot_id] = {
            "source": evidence.provider,
            "evidence_id": str(evidence.id),
            "captured_at": evidence.captured_at.isoformat(),
            "pool": proof["pool"],
            "mint": proof["mint"],
            "vault": proof["vault"],
            "slot": proof["slot"],
            "verified_check": "vault_identity",
        }
    return result


def _security_input_blockers(
    holder: dict | None, rugcheck: dict | None, pair_vault: dict | None
) -> dict[str, str]:
    """Explain why provider evidence cannot yet populate these scoring inputs."""
    holder_blocker = holder["scoring_blocker"] if holder else "fresh_holder_scan_missing"
    risk_blocker = (
        "risk_check_coverage_unknown" if rugcheck else "fresh_risk_report_missing"
    )
    return {
        "top10_holder_pct": holder_blocker,
        "holder_risk_clear": holder_blocker,
        "liquidity_risk_clear": (
            "liquidity_pair_risk_check_missing" if pair_vault else "liquidity_pair_evidence_missing"
        ),
        "honeypot_detected": risk_blocker,
        "rug_indicator_detected": risk_blocker,
    }



def _latest_holder_evidence(
    session: Session,
    token_ids: list,
    *,
    moment: datetime,
    max_age_seconds: int,
) -> dict:
    if not token_ids:
        return {}
    rows = session.scalars(
        select(TokenSecuritySnapshot)
        .join(CollectionRun, CollectionRun.collection_id == TokenSecuritySnapshot.collection_id)
        .where(
            TokenSecuritySnapshot.provider == "helius",
            TokenSecuritySnapshot.token_id.in_(token_ids),
            TokenSecuritySnapshot.captured_at >= moment - timedelta(seconds=max_age_seconds),
            TokenSecuritySnapshot.captured_at <= moment,
        )
        .order_by(
            TokenSecuritySnapshot.captured_at.desc(),
            CollectionRun.started_at.desc(),
        )
    ).all()
    latest_by_token: dict = {}
    for evidence in rows:
        if evidence.token_id in latest_by_token:
            continue
        # The latest scan wins even when incomplete; never fall back to an older complete scan.
        latest_by_token[evidence.token_id] = evidence.normalized_evidence
    result: dict = {}
    for token_id, payload in latest_by_token.items():
        if not isinstance(payload, dict):
            continue
        scan = payload.get("holder_scan")
        if not isinstance(scan, dict) or not isinstance(scan.get("complete"), bool):
            continue
        percentage = scan.get("top10_holder_pct")
        if scan["complete"]:
            try:
                value = (
                    Decimal(percentage)
                    if isinstance(percentage, (str, int)) and not isinstance(percentage, bool)
                    else None
                )
            except (ValueError, ArithmeticError):
                value = None
            if value is None or not value.is_finite() or not Decimal(0) <= value <= Decimal(100):
                continue
            percentage = str(value)
        else:
            percentage = None
        result[token_id] = {
            "complete": scan["complete"],
            "pages_fetched": _nonnegative_int(scan.get("pages_fetched")),
            "account_count": _nonnegative_int(scan.get("account_count")),
            "unique_owner_count": _nonnegative_int(scan.get("unique_owner_count")),
            "top10_holder_pct": percentage,
            "pumpswap_vault_adjustment": (
                scan.get("pumpswap_vault_adjustment") if scan["complete"] else None
            ),
            "balance_coverage": scan.get("balance_coverage") if scan["complete"] else None,
            "scoring_eligible": False,
            "scoring_blocker": (
                "holder_account_classification_unverified"
                if scan["complete"] else "holder_scan_incomplete"
            ),
            "reason": scan.get("reason") if isinstance(scan.get("reason"), str) else None,
            "scope_note": (
                scan.get("scope_note") if isinstance(scan.get("scope_note"), str) else None
            ),
        }
    return result


def _latest_rugcheck_evidence(
    session: Session,
    token_ids: list,
    *,
    moment: datetime,
    max_age_seconds: int,
) -> dict:
    if not token_ids:
        return {}
    rows = session.scalars(
        select(TokenSecuritySnapshot)
        .join(CollectionRun, CollectionRun.collection_id == TokenSecuritySnapshot.collection_id)
        .where(
            TokenSecuritySnapshot.provider == "rugcheck",
            TokenSecuritySnapshot.token_id.in_(token_ids),
            TokenSecuritySnapshot.captured_at >= moment - timedelta(seconds=max_age_seconds),
            TokenSecuritySnapshot.captured_at <= moment,
        )
        .order_by(
            TokenSecuritySnapshot.captured_at.desc(),
            CollectionRun.started_at.desc(),
            TokenSecuritySnapshot.id.desc(),
        )
    ).all()
    latest: dict = {}
    for evidence in rows:
        if evidence.token_id in latest:
            continue
        payload = evidence.normalized_evidence
        summary = payload.get("rugcheck_summary") if isinstance(payload, dict) else None
        # The newest observation wins, even when malformed; do not revive stale evidence.
        latest[evidence.token_id] = summary if isinstance(summary, dict) else None
    return latest


def _latest_authority_evidence(
    session: Session,
    token_ids: list,
    *,
    moment: datetime,
    max_age_seconds: int,
) -> dict:
    if not token_ids:
        return {}
    rows = session.scalars(
        select(TokenSecuritySnapshot)
        .join(CollectionRun, CollectionRun.collection_id == TokenSecuritySnapshot.collection_id)
        .where(
            TokenSecuritySnapshot.provider == "solana_rpc",
            TokenSecuritySnapshot.token_id.in_(token_ids),
            TokenSecuritySnapshot.captured_at >= moment - timedelta(seconds=max_age_seconds),
            TokenSecuritySnapshot.captured_at <= moment,
        )
        .order_by(
            TokenSecuritySnapshot.captured_at.desc(),
            CollectionRun.started_at.desc(),
            TokenSecuritySnapshot.id.desc(),
        )
    ).all()
    latest: dict = {}
    for evidence in rows:
        if evidence.token_id in latest:
            continue
        payload = evidence.normalized_evidence
        mint = payload.get("mint_authorities") if isinstance(payload, dict) else None
        # Incomplete latest observations override older states.
        latest[evidence.token_id] = mint if isinstance(mint, dict) else None
    return latest


def _latest_price_structures(
    session: Session,
    pair_ids: list,
    *,
    moment: datetime,
    max_age_seconds: int,
) -> dict:
    if not pair_ids:
        return {}
    rows = session.scalars(
        select(MarketCandle)
        .where(
            MarketCandle.provider == "geckoterminal",
            MarketCandle.interval == "1m",
            MarketCandle.pair_id.in_(pair_ids),
            MarketCandle.opened_at >= moment - timedelta(minutes=30),
            MarketCandle.opened_at <= moment,
            MarketCandle.observed_at
            >= moment - timedelta(seconds=min(max_age_seconds, 300)),
            MarketCandle.observed_at <= moment,
        )
        .order_by(
            MarketCandle.pair_id,
            MarketCandle.observed_at.desc(),
            MarketCandle.opened_at.desc(),
        )
    ).all()
    candles_by_pair: dict = {}
    latest_batch: dict = {}
    for row in rows:
        batch = latest_batch.setdefault(
            row.pair_id, (row.observed_at, row.collection_id)
        )
        if (row.observed_at, row.collection_id) != batch:
            continue
        candles_by_pair.setdefault(row.pair_id, []).append(
            MinuteCandle(
                opened_at=row.opened_at,
                open=row.open,
                high=row.high,
                low=row.low,
                close=row.close,
                volume=row.volume,
                quality_flags=tuple(row.quality_flags or ()),
            )
        )
    return {
        pair_id: evaluate_price_structure(candles, now=moment)
        for pair_id, candles in candles_by_pair.items()
    }


def _latest_execution_cost_checks(
    session: Session,
    snapshot_ids: list,
    *,
    moment: datetime,
) -> dict:
    if not snapshot_ids:
        return {}
    freshness = timedelta(seconds=60)
    rows = session.scalars(
        select(ExecutionCostCheck)
        .where(
            ExecutionCostCheck.snapshot_id.in_(snapshot_ids),
            ExecutionCostCheck.checked_at >= moment - freshness,
            ExecutionCostCheck.checked_at <= moment,
            ExecutionCostCheck.quote_observed_at >= moment - freshness,
            ExecutionCostCheck.quote_observed_at <= moment,
        )
        .order_by(ExecutionCostCheck.checked_at.desc(), ExecutionCostCheck.id.desc())
    ).all()
    latest = {}
    for check in rows:
        latest.setdefault(check.snapshot_id, check)
    return latest


def _structure_dict(structure: PriceStructure | None) -> dict | None:
    if structure is None:
        return None
    return {
        "points": structure.points,
        "entry_confirmed": structure.entry_confirmed,
        "reason": structure.reason,
    }


def _execution_cost_dict(check: ExecutionCostCheck | None) -> dict | None:
    if check is None:
        return None
    return {
        "source": check.source,
        "checked_at": check.checked_at.isoformat(),
        "quote_observed_at": check.quote_observed_at.isoformat(),
        "buy_size_sol": _decimal(check.buy_size_sol),
        "estimated_round_trip_cost_bps": _decimal(check.estimated_round_trip_cost_bps),
        "maximum_allowed_bps": _decimal(check.maximum_allowed_bps),
        "passed": check.passed,
    }


def _nonnegative_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _authority_revoked(evidence: object, field: str) -> bool | None:
    if not isinstance(evidence, dict) or evidence.get("complete") is not True:
        return None
    value = evidence.get(field)
    return value if isinstance(value, bool) else None


def _token_extensions_reviewed(evidence: object) -> bool | None:
    if not isinstance(evidence, dict):
        return None
    extensions = evidence.get("token_2022_extensions")
    if not isinstance(extensions, dict) or extensions.get("complete") is not True:
        return None
    review_required = extensions.get("review_required")
    return not review_required if isinstance(review_required, bool) else None


def _decimal(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None
