from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from meme_coin_intelligence.analytics.backtest import (
    BacktestConfig,
    BacktestObservation,
    run_backtest,
)
from meme_coin_intelligence.api.mcis import BacktestRequest, backtest_safe_decision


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
    assert result.skipped_missing_exit == 1
    assert result.skipped_invalid_entry == 0


def test_backtest_skips_exit_after_allowed_delay() -> None:
    start = datetime(2026, 11, 1, tzinfo=UTC)
    rows = [
        BacktestObservation("mint", start, Decimal("1"), "BUY", "pool-a"),
        BacktestObservation("mint", start + timedelta(minutes=14), Decimal("2"), "WATCH", "pool-a"),
        BacktestObservation("mint", start + timedelta(minutes=21), Decimal("3"), "WATCH", "pool-a"),
    ]
    result = run_backtest(rows, BacktestConfig(sol_usd_price=Decimal("200")))
    assert result.trades == ()
    assert result.skipped == 1


def test_backtest_uses_first_valid_exit_inside_allowed_delay() -> None:
    start = datetime(2026, 11, 1, tzinfo=UTC)
    rows = [
        BacktestObservation("mint", start, Decimal("1"), "BUY"),
        BacktestObservation("mint", start + timedelta(minutes=16), Decimal("1.2"), "WATCH"),
        BacktestObservation("mint", start + timedelta(minutes=20), Decimal("3"), "WATCH"),
    ]
    result = run_backtest(rows, BacktestConfig(sol_usd_price=Decimal("200")))
    assert len(result.trades) == 1
    assert result.trades[0].exit_at == start + timedelta(minutes=16)


def test_backtest_rejects_negative_exit_delay() -> None:
    with pytest.raises(ValueError, match="max_exit_delay"):
        run_backtest(
            [],
            BacktestConfig(
                sol_usd_price=Decimal("200"), max_exit_delay=timedelta(seconds=-1)
            ),
        )


def test_backtest_api_has_explicit_exit_delay_assumption() -> None:
    request = BacktestRequest(
        sol_usd_price=Decimal("200"), fee_bps_per_side=100, slippage_bps_per_side=100
    )
    assert request.max_exit_delay_minutes == 5
    with pytest.raises(ValueError):
        BacktestRequest(
            sol_usd_price=Decimal("200"),
            fee_bps_per_side=100,
            slippage_bps_per_side=100,
            max_exit_delay_minutes=-1,
        )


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


def test_backtest_reports_missing_entries_and_realized_drawdown() -> None:
    start = datetime(2026, 11, 1, tzinfo=UTC)
    rows = [
        BacktestObservation("a", start, None, "BUY", "pool-a"),
        BacktestObservation("b", start + timedelta(minutes=1), Decimal("1"), "BUY", "pool-b"),
        BacktestObservation("c", start + timedelta(minutes=2), Decimal("1"), "BUY", "pool-c"),
        BacktestObservation("b", start + timedelta(minutes=16), Decimal("0.5"), "WATCH", "pool-b"),
        BacktestObservation("d", start + timedelta(minutes=17), Decimal("1"), "BUY", "pool-d"),
    ]
    result = run_backtest(
        rows,
        BacktestConfig(
            sol_usd_price=Decimal("200"),
            fee_bps_per_side=Decimal(0),
            slippage_bps_per_side=Decimal(0),
        ),
    )
    assert len(result.trades) == 1
    assert result.max_realized_drawdown_pct == Decimal("50")
    assert result.skipped == 2
    assert result.skipped_invalid_entry == 1
    assert result.skipped_missing_exit == 1
    assert result.ignored_while_open == 1
    assert result.skipped_no_capital == 0
    assert result.skipped == (
        result.skipped_invalid_entry + result.skipped_missing_exit + result.skipped_no_capital
    )


@pytest.mark.parametrize("risk,quality,security,score", [
    ("UNKNOWN", "COMPLETE", 20, 90),
    ("PASS", "INCOMPLETE", 20, 90),
    ("PASS", "COMPLETE", None, 90),
    ("PASS", "COMPLETE", 15, 90),
    ("PASS", "COMPLETE", 20, None),
    ("PASS", "COMPLETE", 20, 80),
])
def test_historical_buy_with_missing_or_unsafe_evidence_becomes_watch(
    risk: str, quality: str, security: int | None, score: int | None
) -> None:
    assert backtest_safe_decision("BUY", risk, quality, score, {"security": security}) == "WATCH"


def test_only_complete_safe_historical_buy_is_eligible() -> None:
    assert backtest_safe_decision("BUY", "PASS", "COMPLETE", 89, {"security": 20}) == "BUY"
