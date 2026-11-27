from decimal import Decimal

from meme_coin_intelligence.analytics.candles import normalize_minute_candles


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
