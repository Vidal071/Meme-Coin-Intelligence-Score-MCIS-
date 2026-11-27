"""Normalize one-minute OHLCV values while retaining explicit data quality flags."""

from dataclasses import dataclass
from datetime import UTC, datetime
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
