from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from runpy import run_path

import pytest

from meme_coin_intelligence.analytics.backtest import BacktestConfig
from meme_coin_intelligence.research.strategy_search import (
    CANDIDATES,
    ResearchRow,
    build_observations,
    evaluate_candidate,
    walk_forward,
)


def row(minute: int, price: str, *, security: bool | None = True) -> ResearchRow:
    return ResearchRow(
        "mint",
        "pool",
        datetime(2026, 11, 1, tzinfo=UTC) + timedelta(minutes=minute),
        Decimal(price),
        Decimal("30000"),
        Decimal("1000") if minute % 30 == 0 else Decimal("2000"),
        7,
        3,
        security,
        True,
        datetime(2026, 11, 1, tzinfo=UTC) + timedelta(minutes=minute),
    )


def test_signal_uses_later_entry_and_horizon_exit() -> None:
    rows = [row(0, "1"), row(1, "1.04"), row(2, "1.08"), row(17, "1.2")]
    observations = build_observations(rows, CANDIDATES[0])
    assert [(item.captured_at.minute, item.signal) for item in observations] == [
        (0, "WATCH"),
        (1, "WATCH"),
        (2, "BUY"),
        (17, "WATCH"),
    ]
    result = evaluate_candidate(rows, CANDIDATES[0], BacktestConfig(sol_usd_price=Decimal("200")))
    assert len(result.trades) == 1
    assert result.trades[0].entry_price_usd == Decimal("1.08")


def test_unknown_security_blocks_research_entry() -> None:
    assert all(
        item.signal != "BUY"
        for item in build_observations(
            [row(0, "1"), row(1, "1.04", security=None), row(2, "1.08")], CANDIDATES[0]
        )
    )


def test_late_evidence_cannot_fill_before_it_was_available() -> None:
    rows = [row(0, "1"), row(1, "1.04"), row(2, "1.08"), row(3, "1.1"), row(18, "1.2")]
    delayed = ResearchRow(
        **{
            **rows[1].__dict__,
            "decision_ready_at": rows[1].observed_at + timedelta(seconds=90),
        }
    )
    assert all(
        item.signal != "BUY"
        for item in build_observations([rows[0], delayed, rows[2]], CANDIDATES[0])
    )
    just_in_time = ResearchRow(
        **{
            **rows[1].__dict__,
            "decision_ready_at": rows[1].observed_at + timedelta(seconds=30),
        }
    )
    result = build_observations([rows[0], just_in_time, rows[2], rows[3], rows[4]], CANDIDATES[0])
    assert next(item for item in result if item.signal == "BUY").captured_at == rows[2].observed_at


def test_no_next_snapshot_is_counted_as_missing_entry() -> None:
    rows = [row(0, "1"), row(1, "1.04")]
    result = evaluate_candidate(rows, CANDIDATES[0], BacktestConfig(sol_usd_price=Decimal(200)))
    assert result.trades == ()
    assert result.skipped_invalid_entry == 1


def test_walk_forward_refuses_to_select_on_small_sample() -> None:
    rows = [row(minute, "1") for minute in range(10)]
    result = walk_forward(rows, BacktestConfig(sol_usd_price=Decimal(200)))
    assert result["status"] == "insufficient_training_trades"
    assert result["selected"] is None
    assert result["test"] is None


def test_walk_forward_reports_selected_holdout_and_cost_stress() -> None:
    rows = []
    for episode in range(120):
        base = episode * 30
        rows.extend(
            [row(base, "1"), row(base + 1, "1.04"), row(base + 2, "1.08"), row(base + 17, "1.2")]
        )
    result = walk_forward(rows, BacktestConfig(sol_usd_price=Decimal("200")))
    assert result["status"] == "research_only"
    assert result["selected"] in {candidate.name for candidate in CANDIDATES}
    assert result["test"]["trades"] >= 30
    assert Decimal(result["test_plus_50bps_each_side"]["net_pnl_usd"]) < Decimal(
        result["test"]["net_pnl_usd"]
    )
    assert Decimal(result["test"]["gross_price_move_to_break_even_pct"]) > 4
    assert Decimal(result["test_plus_50bps_each_side"]["gross_price_move_to_break_even_pct"]) > 6


def test_timestamps_must_be_timezoned() -> None:
    bad = ResearchRow(
        "mint",
        "pool",
        datetime(2026, 11, 1),
        Decimal(1),
        Decimal(30000),
        Decimal(1000),
        7,
        3,
        True,
        True,
    )
    with pytest.raises(ValueError, match="timezone"):
        build_observations([bad], CANDIDATES[0])


def test_csv_loader_keeps_unknown_safety_evidence_unknown(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parents[2] / "scripts" / "strategy_search.py"
    load_rows = run_path(str(script), run_name="research_test")["load_rows"]
    csv_path = tmp_path / "observations.csv"
    csv_path.write_text(
        "token_address,pair_address,observed_at,price_usd,liquidity_usd,"
        "volume_5m_usd,buys_5m,sells_5m,security_pass,execution_cost_pass,decision_ready_at\n"
        "mint,pool,2026-11-01T00:00:00Z,1,30000,1000,7,3,,true,\n",
        encoding="utf-8",
    )
    assert load_rows(csv_path)[0].security_pass is None
