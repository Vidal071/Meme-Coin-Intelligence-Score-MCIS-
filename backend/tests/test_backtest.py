from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from meme_coin_intelligence.analytics.backtest import (
    BacktestConfig,
    BacktestObservation,
    run_backtest,
)


def test_backtest_uses_only_future_horizon_fill_and_explicit_costs() -> None:
    start = datetime(2026, 11, 1, tzinfo=UTC)
    rows = [
        BacktestObservation("mint", start, Decimal("1"), "BUY"),
        BacktestObservation("mint", start + timedelta(minutes=14), Decimal("1.5"), "WATCH"),
        BacktestObservation("mint", start + timedelta(minutes=15), Decimal("1.1"), "WATCH"),
    ]
    result = run_backtest(
        rows,
        BacktestConfig(sol_usd_price=Decimal("200")),
    )
    assert len(result.trades) == 1
    assert result.trades[0].exit_at == start + timedelta(minutes=15)
    assert result.trades[0].fees_usd > 0
    assert result.trades[0].slippage_usd > 0
    assert result.trades[0].net_pnl_usd < Decimal("1")


def test_backtest_skips_buy_without_a_horizon_exit() -> None:
    start = datetime(2026, 11, 1, tzinfo=UTC)
    result = run_backtest(
        [BacktestObservation("mint", start, Decimal("1"), "BUY")],
        BacktestConfig(sol_usd_price=Decimal("200")),
    )
    assert result.trades == ()
    assert result.skipped == 1


def test_backtest_does_not_exit_on_a_different_pair() -> None:
    start = datetime(2026, 11, 1, tzinfo=UTC)
    result = run_backtest(
        [
            BacktestObservation("mint", start, Decimal("1"), "BUY", "pool-a"),
            BacktestObservation(
                "mint", start + timedelta(minutes=15), Decimal("1.1"), "WATCH", "pool-b"
            ),
        ],
        BacktestConfig(sol_usd_price=Decimal("200")),
    )
    assert result.trades == ()
    assert result.skipped == 1


def test_backtest_requires_explicit_positive_sol_price() -> None:
    with pytest.raises(ValueError):
        run_backtest([], BacktestConfig(sol_usd_price=Decimal(0)))
