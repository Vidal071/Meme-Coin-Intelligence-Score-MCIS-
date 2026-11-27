"""Internal pair observation. Missing market fields stay None."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

NORMALIZATION_VERSION = 1
WINDOWS = ("5m", "1h", "6h", "24h")
SOURCE_WINDOW_KEYS = {"5m": "m5", "1h": "h1", "6h": "h6", "24h": "h24"}


@dataclass(frozen=True)
class WindowObservation:
    window: str
    volume: Decimal | None
    buys: int | None
    sells: int | None
    price_change: Decimal | None


@dataclass(frozen=True)
class NormalizedPair:
    normalization_version: int
    chain: str | None
    pair_address: str | None
    dex_id: str | None
    base_address: str | None
    quote_address: str | None
    price: Decimal | None
    liquidity_usd: Decimal | None
    url: str | None
    source_timestamp: datetime | None
    windows: tuple[WindowObservation, ...]


@dataclass(frozen=True)
class QualityFlag:
    field: str
    flag_code: str
    severity: str
    details: dict[str, Any] | None = None
