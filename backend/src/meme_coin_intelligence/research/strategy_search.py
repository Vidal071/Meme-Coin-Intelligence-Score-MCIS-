"""Predeclared, research-only hypotheses evaluated on timestamped observations.

This module does not change production MCIS decisions or authorize execution.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from meme_coin_intelligence.analytics.backtest import (
    BacktestConfig,
    BacktestObservation,
    BacktestResult,
    run_backtest,
)


@dataclass(frozen=True)
class ResearchRow:
    token_address: str
    pair_address: str
    observed_at: datetime
    price_usd: Decimal | None
    liquidity_usd: Decimal | None
    volume_5m_usd: Decimal | None
    buys_5m: int | None
    sells_5m: int | None
    security_pass: bool | None
    execution_cost_pass: bool | None
    decision_ready_at: datetime | None = None


@dataclass(frozen=True)
class Candidate:
    name: str
    min_price_gain: Decimal
    min_volume_ratio: Decimal
    min_buy_ratio: Decimal
    min_liquidity_usd: Decimal


# Freeze the grid before looking at outcomes. Changes require a new experiment version.
CANDIDATES = (
    Candidate(
        "momentum_v1_conservative",
        Decimal("0.03"),
        Decimal("1.5"),
        Decimal("0.65"),
        Decimal("20000"),
    ),
    Candidate(
        "momentum_v1_standard", Decimal("0.02"), Decimal("1.2"), Decimal("0.60"), Decimal("10000")
    ),
    Candidate(
        "momentum_v1_liquid", Decimal("0.01"), Decimal("1.2"), Decimal("0.60"), Decimal("30000")
    ),
)


def build_observations(rows: list[ResearchRow], candidate: Candidate) -> list[BacktestObservation]:
    """Decide at observation t, fill at the first later observation within 5m.

    Only one signal per pair per 15-minute interval is emitted to avoid counting
    overlapping snapshots as independent opportunities.
    """
    by_pair: dict[tuple[str, str], list[ResearchRow]] = defaultdict(list)
    for row in rows:
        if row.observed_at.tzinfo is None or row.observed_at.utcoffset() is None:
            raise ValueError("observed_at must include a timezone")
        if row.decision_ready_at is not None and (
            row.decision_ready_at.tzinfo is None or row.decision_ready_at.utcoffset() is None
        ):
            raise ValueError("decision_ready_at must include a timezone")
        by_pair[row.token_address, row.pair_address].append(row)
    output: list[BacktestObservation] = []
    for (token, pair), series in by_pair.items():
        series.sort(key=lambda row: row.observed_at)
        last_signal: datetime | None = None
        entries: set[datetime] = set()
        for previous, current in zip(series, series[1:], strict=False):
            if not (
                timedelta(0) < current.observed_at - previous.observed_at <= timedelta(minutes=5)
            ):
                continue
            if last_signal is not None and current.observed_at - last_signal < timedelta(
                minutes=15
            ):
                continue
            if not _qualifies(previous, current, candidate):
                continue
            last_signal = current.observed_at
            # No fill is inferred from the same quote used to decide. An absent
            # or late later observation becomes an explicit skipped entry.
            entry = next(
                (
                    row
                    for row in series
                    if current.decision_ready_at
                    < row.observed_at
                    <= current.decision_ready_at + timedelta(minutes=5)
                    and row.observed_at <= current.observed_at + timedelta(minutes=5)
                ),
                None,
            )
            if entry is None:
                output.append(BacktestObservation(token, current.observed_at, None, "BUY", pair))
            else:
                entries.add(entry.observed_at)
        for row in series:
            output.append(
                BacktestObservation(
                    token,
                    row.observed_at,
                    row.price_usd,
                    "BUY" if row.observed_at in entries else "WATCH",
                    pair,
                )
            )
    return output


def _qualifies(previous: ResearchRow, current: ResearchRow, candidate: Candidate) -> bool:
    if current.security_pass is not True or current.execution_cost_pass is not True:
        return False
    if current.decision_ready_at is None or not (
        current.observed_at
        <= current.decision_ready_at
        <= current.observed_at + timedelta(seconds=60)
    ):
        return False
    prices = (previous.price_usd, current.price_usd)
    volumes = (previous.volume_5m_usd, current.volume_5m_usd)
    if any(value is None or value <= 0 for value in (*prices, *volumes)):
        return False
    if current.liquidity_usd is None or current.liquidity_usd < candidate.min_liquidity_usd:
        return False
    buys, sells = current.buys_5m, current.sells_5m
    if buys is None or sells is None or buys < 0 or sells < 0 or buys + sells < 10:
        return False
    return (
        candidate.min_price_gain <= current.price_usd / previous.price_usd - 1 <= Decimal("0.15")
        and current.volume_5m_usd / previous.volume_5m_usd >= candidate.min_volume_ratio
        and Decimal(buys) / Decimal(buys + sells) >= candidate.min_buy_ratio
    )


def evaluate_candidate(
    rows: list[ResearchRow], candidate: Candidate, config: BacktestConfig
) -> BacktestResult:
    return run_backtest(build_observations(rows, candidate), config)


def walk_forward(rows: list[ResearchRow], config: BacktestConfig) -> dict:
    """Choose one frozen candidate on the earlier 70% of time; report untouched tail.

    A missing exit is valued at a full position loss in the conservative bound;
    this is a stress scenario, not a measured trade return.
    """
    if config.fee_bps_per_side > 9950 or config.slippage_bps_per_side >= 9950:
        raise ValueError("cost assumptions must leave room for the +50 bps stress case")
    times = sorted({row.observed_at for row in rows})
    if len(times) < 10:
        raise ValueError("at least 10 distinct observation times are required")
    split = times[int(len(times) * 0.7)]
    train = [
        row
        for row in rows
        if row.observed_at < split
        and (row.decision_ready_at is None or row.decision_ready_at < split)
    ]
    test = [row for row in rows if row.observed_at >= split]
    training = [
        (candidate, evaluate_candidate(train, candidate, config)) for candidate in CANDIDATES
    ]
    # No winner if the training sample cannot support a comparison.
    eligible = [(candidate, result) for candidate, result in training if len(result.trades) >= 30]
    chosen = (
        max(eligible, key=lambda item: (item[1].return_pct, item[0].name))[0] if eligible else None
    )
    result = evaluate_candidate(test, chosen, config) if chosen else None
    holdout_ready = result is not None and len(result.trades) >= 30
    stressed_config = BacktestConfig(
        sol_usd_price=config.sol_usd_price,
        position_size_sol=config.position_size_sol,
        horizon=config.horizon,
        max_exit_delay=config.max_exit_delay,
        fee_bps_per_side=config.fee_bps_per_side + Decimal("50"),
        slippage_bps_per_side=config.slippage_bps_per_side + Decimal("50"),
    )
    stressed = evaluate_candidate(test, chosen, stressed_config) if chosen else None
    return {
        "split_at": split.isoformat(),
        "train": {candidate.name: _metrics(value, config) for candidate, value in training},
        "selected": chosen.name if chosen else None,
        "test": _metrics(result, config) if result else None,
        "test_plus_50bps_each_side": _metrics(stressed, stressed_config) if stressed else None,
        "status": (
            "research_only"
            if holdout_ready
            else "insufficient_holdout_trades"
            if chosen
            else "insufficient_training_trades"
        ),
    }


def _metrics(result: BacktestResult, config: BacktestConfig) -> dict:
    ordered_winners = sorted((trade.net_pnl_usd for trade in result.trades), reverse=True)
    missing_exit_stress_usd = result.skipped_missing_exit * (
        config.position_size_sol * config.sol_usd_price
    )
    fee = config.fee_bps_per_side / Decimal(10000)
    slip = config.slippage_bps_per_side / Decimal(10000)
    break_even_pct = (
        (Decimal(1) + fee) * (Decimal(1) + slip)
        / ((Decimal(1) - fee) * (Decimal(1) - slip)) - Decimal(1)
    ) * Decimal(100)
    return {
        "trades": len(result.trades),
        "skipped": result.skipped,
        "missing_exit": result.skipped_missing_exit,
        "net_pnl_usd": str(result.net_pnl_usd),
        "net_pnl_without_top_3_usd": str(result.net_pnl_usd - sum(ordered_winners[:3], Decimal(0))),
        "missing_exit_full_loss_stress_usd": str(result.net_pnl_usd - missing_exit_stress_usd),
        "max_realized_drawdown_pct": str(result.max_realized_drawdown_pct),
        "gross_price_move_to_break_even_pct": str(break_even_pct),
    }
