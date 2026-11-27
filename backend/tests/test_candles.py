from datetime import UTC, datetime, timedelta
from decimal import Decimal

from meme_coin_intelligence.analytics.candles import (
    MinuteCandle,
    evaluate_price_structure,
    normalize_minute_candles,
)


def test_normalize_minute_candles_sorts_rows_and_keeps_missing_unknown() -> None:
    candles = normalize_minute_candles(
        {
            "data": {
                "attributes": {
                    "ohlcv_list": [
                        [120, 2, 3, 1, 2, 10],
                        [60, 1, 2, 0.5, 1.5, 5],
                        [180, 3, 4, 2, None, 12],
                    ]
                }
            }
        }
    )
    assert len(candles) == 3
    assert [item.opened_at.timestamp() for item in candles] == [60, 120, 180]
    assert candles[0].close == Decimal("1.5")
    assert candles[0].usable is True
    assert candles[2].close is None
    assert candles[2].quality_flags == ("close_missing_or_invalid",)


def test_normalize_candles_preserves_negative_values_and_marks_duplicates() -> None:
    candles = normalize_minute_candles(
        {
            "data": {
                "attributes": {
                    "ohlcv_list": [
                        [60, -1, 2, 0, 1, 5],
                        [60, -1, 2, 0, 1, 5],
                    ]
                }
            }
        }
    )
    assert len(candles) == 1
    assert candles[0].open == Decimal("-1")
    assert "open_negative" in candles[0].quality_flags
    assert "duplicate_timestamp" in candles[0].quality_flags
    assert candles[0].usable is False


def test_malformed_candle_payload_returns_no_rows() -> None:
    assert normalize_minute_candles({"data": {"attributes": {"ohlcv_list": "bad"}}}) == []


def test_price_structure_requires_complete_closed_bars_and_confirms_breakout() -> None:
    now = datetime(2026, 11, 28, 12, 15, tzinfo=UTC)
    candles = _two_bars(now, current_low=9, current_high=12, current_close=11, volume=15)
    result = evaluate_price_structure(candles, now=now)
    assert result.points == 10
    assert result.entry_confirmed is True
    assert result.reason == "volume_confirmed_breakout"


def test_higher_high_and_higher_low_without_volume_confirmation_scores_eight() -> None:
    now = datetime(2026, 11, 28, 12, 15, tzinfo=UTC)
    result = evaluate_price_structure(
        _two_bars(now, current_low=9, current_high=12, current_close=11, volume=12),
        now=now,
    )
    assert result.points == 8
    assert result.entry_confirmed is False


def test_lower_low_scores_zero_and_missing_bar_stays_unknown() -> None:
    now = datetime(2026, 11, 28, 12, 15, tzinfo=UTC)
    lower_low = evaluate_price_structure(
        _two_bars(now, current_low=7, current_high=12, current_close=11, volume=20),
        now=now,
    )
    assert lower_low.points == 0 and lower_low.entry_confirmed is False
    missing = _two_bars(now, current_low=9, current_high=12, current_close=11, volume=20)
    unknown = evaluate_price_structure(missing[:-1], now=now)
    assert unknown.points is None
    assert unknown.reason == "two_complete_five_minute_bars_required"


def _two_bars(
    now: datetime,
    *,
    current_low: int,
    current_high: int,
    current_close: int,
    volume: int,
) -> list[MinuteCandle]:
    current_bucket = now - timedelta(minutes=10)
    current_bucket = current_bucket.replace(second=0, microsecond=0)
    current_bucket -= timedelta(minutes=current_bucket.minute % 5)
    first_bucket = current_bucket - timedelta(minutes=5)
    candles = []
    for bucket, low, high, close, bar_volume in (
        (first_bucket, 8, 10, 9, 10),
        (current_bucket, current_low, current_high, current_close, volume),
    ):
        for minute in range(5):
            candles.append(
                MinuteCandle(
                    opened_at=bucket + timedelta(minutes=minute),
                    open=Decimal(low),
                    high=Decimal(high),
                    low=Decimal(low),
                    close=Decimal(close),
                    volume=Decimal(bar_volume),
                    quality_flags=(),
                )
            )
    return candles
