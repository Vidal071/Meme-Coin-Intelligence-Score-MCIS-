"""Normalize one-minute OHLCV values while retaining explicit data quality flags."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

_FIELDS = ("open", "high", "low", "close", "volume")


@dataclass(frozen=True)
class MinuteCandle:
    opened_at: datetime
    open: Decimal | None
    high: Decimal | None
    low: Decimal | None
    close: Decimal | None
    volume: Decimal | None
    quality_flags: tuple[str, ...]

    @property
    def usable(self) -> bool:
        return not self.quality_flags and all(getattr(self, field) is not None for field in _FIELDS)


@dataclass(frozen=True)
class PriceStructure:
    points: int | None
    entry_confirmed: bool
    reason: str | None


@dataclass(frozen=True)
class _FiveMinuteBar:
    opened_at: datetime
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


def evaluate_price_structure(
    candles: list[MinuteCandle], *, now: datetime, max_latest_bar_age_seconds: int = 300
) -> PriceStructure:
    """Score two complete, closed, contiguous five-minute bars from 1m candles."""
    minute_by_time = {
        candle.opened_at: candle
        for candle in candles
        if candle.usable
        and candle.opened_at.second == 0
        and candle.opened_at.microsecond == 0
        and candle.opened_at + timedelta(minutes=1) <= now
    }
    groups: dict[datetime, list[MinuteCandle]] = {}
    for candle in minute_by_time.values():
        minute = int(candle.opened_at.timestamp())
        bucket = datetime.fromtimestamp((minute // 300) * 300, tz=UTC)
        groups.setdefault(bucket, []).append(candle)
    bars = [
        bar
        for bucket, group in groups.items()
        if (bar := _five_minute_bar(bucket, group)) is not None
    ]
    bars.sort(key=lambda bar: bar.opened_at)
    if len(bars) < 2:
        return PriceStructure(None, False, "two_complete_five_minute_bars_required")
    previous, current = bars[-2:]
    end_time = current.opened_at + timedelta(minutes=5)
    if end_time > now or (now - end_time).total_seconds() > max_latest_bar_age_seconds:
        return PriceStructure(None, False, "latest_five_minute_bar_stale")
    if previous.opened_at + timedelta(minutes=5) != current.opened_at:
        return PriceStructure(None, False, "five_minute_bar_gap")
    if current.low < previous.low:
        return PriceStructure(0, False, "lower_low")
    if current.low > previous.low and current.high <= previous.high:
        return PriceStructure(6, False, "higher_low_without_higher_high")
    if current.low > previous.low and current.high > previous.high:
        if (
            current.close > previous.high
            and previous.volume > 0
            and current.volume >= previous.volume * Decimal("1.5")
        ):
            return PriceStructure(10, True, "volume_confirmed_breakout")
        return PriceStructure(8, False, "higher_high_and_higher_low")
    return PriceStructure(3, False, "sideways_or_unconfirmed_structure")


def normalize_minute_candles(payload: Any) -> list[MinuteCandle]:
    """Parse documented `[time, open, high, low, close, volume]` rows."""
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    attributes = data.get("attributes") if isinstance(data, dict) else None
    rows = attributes.get("ohlcv_list") if isinstance(attributes, dict) else None
    if not isinstance(rows, list):
        return []
    by_time: dict[datetime, MinuteCandle] = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 6:
            continue
        opened_at = _timestamp(row[0])
        if opened_at is None:
            continue
        values = [_decimal(value) for value in row[1:]]
        flags = _quality_flags(values)
        if opened_at.second != 0 or opened_at.microsecond != 0:
            flags.append("timestamp_not_minute_aligned")
        prior = by_time.get(opened_at)
        if prior is not None:
            flags = sorted({*prior.quality_flags, *flags, "duplicate_timestamp"})
        by_time[opened_at] = MinuteCandle(opened_at, *values, tuple(flags))
    return [by_time[key] for key in sorted(by_time)]


def _timestamp(value: Any) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    try:
        return datetime.fromtimestamp(value, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return None
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def _quality_flags(values: list[Decimal | None]) -> list[str]:
    flags: list[str] = []
    fields = dict(zip(_FIELDS, values, strict=True))
    for field, value in fields.items():
        if value is None:
            flags.append(f"{field}_missing_or_invalid")
        elif value < 0:
            flags.append(f"{field}_negative")
    high, low = fields["high"], fields["low"]
    if high is not None and low is not None and high < low:
        flags.append("high_below_low")
    for field in ("open", "close"):
        value = fields[field]
        if value is not None and high is not None and value > high:
            flags.append(f"{field}_above_high")
        if value is not None and low is not None and value < low:
            flags.append(f"{field}_below_low")
    return flags


def _five_minute_bar(bucket: datetime, candles: list[MinuteCandle]) -> _FiveMinuteBar | None:
    by_time = {candle.opened_at: candle for candle in candles}
    expected = [bucket + timedelta(minutes=offset) for offset in range(5)]
    if any(time not in by_time for time in expected):
        return None
    rows = [by_time[time] for time in expected]
    if not all(candle.usable for candle in rows):
        return None
    return _FiveMinuteBar(
        opened_at=bucket,
        high=max(candle.high for candle in rows if candle.high is not None),
        low=min(candle.low for candle in rows if candle.low is not None),
        close=rows[-1].close,  # type: ignore[arg-type]
        volume=sum((candle.volume for candle in rows if candle.volume is not None), Decimal(0)),
    )
