"""Map one raw DEX pair object onto the internal observation.

Parsing does not coerce a wrong type into a number, and it does not replace
an omitted value with zero. The input mapping is only read.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from meme_coin_intelligence.quality.observation import (
    NORMALIZATION_VERSION,
    SOURCE_WINDOW_KEYS,
    WINDOWS,
    NormalizedPair,
    WindowObservation,
)

_MS_THRESHOLD = 100_000_000_000
_SECONDS_THRESHOLD = 1_000_000_000


def normalize_pair(raw: dict[str, Any]) -> NormalizedPair:
    base = raw.get("baseToken") if isinstance(raw.get("baseToken"), dict) else {}
    quote = raw.get("quoteToken") if isinstance(raw.get("quoteToken"), dict) else {}
    liquidity = raw.get("liquidity") if isinstance(raw.get("liquidity"), dict) else {}
    return NormalizedPair(
        normalization_version=NORMALIZATION_VERSION,
        chain=_chain(raw.get("chainId")),
        pair_address=_text(raw.get("pairAddress")),
        dex_id=_text(raw.get("dexId")),
        base_address=_text(base.get("address")),
        quote_address=_text(quote.get("address")),
        price=_decimal_if_present(raw, "priceUsd"),
        liquidity_usd=_decimal_if_present(liquidity, "usd"),
        url=_text(raw.get("url")),
        source_timestamp=_timestamp(raw.get("pairCreatedAt")),
        windows=tuple(_window(raw, window) for window in WINDOWS),
    )


def _window(raw: dict[str, Any], window: str) -> WindowObservation:
    source_key = SOURCE_WINDOW_KEYS[window]
    volume = raw.get("volume") if isinstance(raw.get("volume"), dict) else {}
    change = raw.get("priceChange") if isinstance(raw.get("priceChange"), dict) else {}
    txns = raw.get("txns") if isinstance(raw.get("txns"), dict) else {}
    txn = txns.get(source_key) if isinstance(txns.get(source_key), dict) else {}
    return WindowObservation(
        window=window,
        volume=_decimal_if_present(volume, source_key),
        buys=_count_if_present(txn, "buys"),
        sells=_count_if_present(txn, "sells"),
        price_change=_decimal_if_present(change, source_key),
    )


def _decimal_if_present(raw: dict[str, Any], key: str) -> Decimal | None:
    if key not in raw or raw.get(key) is None:
        return None
    return _decimal(raw.get(key))


def _count_if_present(raw: dict[str, Any], key: str) -> int | None:
    if key not in raw or raw.get(key) is None:
        return None
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or isinstance(value, float) or value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, str):
        try:
            return Decimal(value.strip())
        except InvalidOperation:
            return None
    return None


def parse_pair_created_at(value: Any) -> datetime | None:
    """Read DEX Screener `pairCreatedAt`. Missing or unreadable stays None."""
    return _timestamp(value)


def _timestamp(value: Any) -> datetime | None:
    number = _whole_number(value)
    if number is None or number < _SECONDS_THRESHOLD:
        return None
    try:
        if number >= _MS_THRESHOLD:
            seconds, millis = divmod(number, 1000)
            moment = datetime.fromtimestamp(seconds, UTC) + timedelta(milliseconds=millis)
        else:
            moment = datetime.fromtimestamp(number, UTC)
    except (OverflowError, OSError, ValueError):
        return None
    return moment


def _whole_number(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _chain(value: Any) -> str | None:
    text = _text(value)
    if text is None:
        return None
    return text.casefold()


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    if value.strip() == "" or value.strip() != value:
        return None
    return value
