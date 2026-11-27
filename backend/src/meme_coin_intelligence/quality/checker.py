"""Flag quality problems without rewriting the observation or the raw payload."""

from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from meme_coin_intelligence.quality.market_context import uncommon_quote_flag, window_age_flags
from meme_coin_intelligence.quality.observation import (
    SOURCE_WINDOW_KEYS,
    NormalizedPair,
    QualityFlag,
)

DEFAULT_SNAPSHOT_MAX_AGE_SECONDS = 900


def check_pair(
    pair: NormalizedPair,
    raw: dict[str, Any],
    *,
    captured_at: datetime,
    evaluated_at: datetime,
    max_age: timedelta,
) -> list[QualityFlag]:
    flags: list[QualityFlag] = []
    _check_price(flags, raw, pair.price)
    _check_liquidity(flags, raw, pair.liquidity_usd)
    _check_windows(flags, raw, pair)
    _check_url(flags, raw)
    _check_source_timestamp(flags, raw, pair.source_timestamp, evaluated_at)
    _check_captured_at(flags, captured_at, evaluated_at, max_age)
    flags.extend(window_age_flags(pair.source_timestamp, captured_at))
    quote_flag = uncommon_quote_flag(pair.quote_address)
    if quote_flag is not None:
        flags.append(quote_flag)
    return flags


def _check_price(flags: list[QualityFlag], raw: dict[str, Any], parsed: Decimal | None) -> None:
    _check_decimal(flags, "price", raw, "priceUsd", parsed)


def _check_liquidity(
    flags: list[QualityFlag], raw: dict[str, Any], parsed: Decimal | None
) -> None:
    liquidity = raw.get("liquidity")
    if not isinstance(liquidity, dict):
        if "liquidity" in raw and liquidity is not None:
            flags.append(_flag("liquidity", "type_mismatch", "warning", liquidity))
            return
        flags.append(QualityFlag("liquidity", "missing", "info", None))
        return
    _check_decimal(flags, "liquidity", liquidity, "usd", parsed)


def _check_windows(
    flags: list[QualityFlag], raw: dict[str, Any], pair: NormalizedPair
) -> None:
    volume = raw.get("volume")
    change = raw.get("priceChange")
    txns = raw.get("txns")
    if "volume" in raw and volume is not None and not isinstance(volume, dict):
        flags.append(_flag("volume", "type_mismatch", "warning", volume))
    if "priceChange" in raw and change is not None and not isinstance(change, dict):
        flags.append(_flag("price_change", "type_mismatch", "warning", change))
    if "txns" in raw and txns is not None and not isinstance(txns, dict):
        flags.append(_flag("txns", "type_mismatch", "warning", txns))
    volume_map = volume if isinstance(volume, dict) else {}
    change_map = change if isinstance(change, dict) else {}
    txn_map = txns if isinstance(txns, dict) else {}
    for observation in pair.windows:
        source_key = SOURCE_WINDOW_KEYS[observation.window]
        if isinstance(volume, dict):
            _check_decimal(
                flags,
                f"volume_{observation.window}",
                volume_map,
                source_key,
                observation.volume,
                missing_flag=False,
            )
        if isinstance(change, dict):
            _check_decimal(
                flags,
                f"price_change_{observation.window}",
                change_map,
                source_key,
                observation.price_change,
                missing_flag=False,
                allow_negative=True,
                flag_zero=False,
            )
        txn = txn_map.get(source_key) if isinstance(txn_map.get(source_key), dict) else {}
        if isinstance(txns, dict) and source_key in txn_map and not isinstance(
            txn_map.get(source_key), dict
        ):
            flags.append(_flag(f"txns_{observation.window}", "type_mismatch", "warning", txn_map))
            continue
        _check_count(flags, f"buys_{observation.window}", txn, "buys", observation.buys)
        _check_count(flags, f"sells_{observation.window}", txn, "sells", observation.sells)


def _check_url(flags: list[QualityFlag], raw: dict[str, Any]) -> None:
    if "url" not in raw or raw.get("url") is None:
        return
    value = raw.get("url")
    if not isinstance(value, str) or value.strip() == "" or value.strip() != value:
        flags.append(_flag("url", "type_mismatch", "warning", value))


def _check_source_timestamp(
    flags: list[QualityFlag],
    raw: dict[str, Any],
    parsed: datetime | None,
    evaluated_at: datetime,
) -> None:
    if "pairCreatedAt" not in raw or raw.get("pairCreatedAt") is None:
        flags.append(QualityFlag("source_timestamp", "missing", "info", None))
        return
    if parsed is None:
        flags.append(
            _flag("source_timestamp", "type_mismatch", "warning", raw.get("pairCreatedAt"))
        )
        return
    if parsed > evaluated_at:
        flags.append(
            QualityFlag(
                "source_timestamp",
                "timestamp_future",
                "warning",
                {"raw": parsed.isoformat()},
            )
        )


def _check_captured_at(
    flags: list[QualityFlag],
    captured_at: datetime,
    evaluated_at: datetime,
    max_age: timedelta,
) -> None:
    if captured_at > evaluated_at:
        flags.append(
            QualityFlag(
                "captured_at",
                "timestamp_future",
                "warning",
                {"raw": captured_at.isoformat()},
            )
        )
        return
    age = evaluated_at - captured_at
    if age > max_age:
        flags.append(
            QualityFlag(
                "captured_at",
                "snapshot_stale",
                "warning",
                {
                    "age_seconds": int(age.total_seconds()),
                    "max_age_seconds": int(max_age.total_seconds()),
                },
            )
        )


def _check_decimal(
    flags: list[QualityFlag],
    field: str,
    raw: dict[str, Any],
    key: str,
    parsed: Decimal | None,
    *,
    missing_flag: bool = True,
    allow_negative: bool = False,
    flag_zero: bool = True,
) -> None:
    if key not in raw or raw.get(key) is None:
        if missing_flag:
            flags.append(QualityFlag(field, "missing", "info", None))
        return
    value = raw.get(key)
    if _decimal_rejected(value):
        flags.append(_flag(field, "type_mismatch", "warning", value))
        return
    if parsed is None or allow_negative:
        return
    if parsed < 0:
        flags.append(QualityFlag(field, "negative_value", "warning", {"raw": format(parsed, "f")}))
        return
    if flag_zero and parsed == 0:
        flags.append(QualityFlag(field, "zero_value", "info", None))


def _check_count(
    flags: list[QualityFlag],
    field: str,
    raw: dict[str, Any],
    key: str,
    parsed: int | None,
) -> None:
    if key not in raw or raw.get(key) is None:
        return
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        flags.append(_flag(field, "type_mismatch", "warning", value))
        return
    if parsed is not None and parsed < 0:
        flags.append(QualityFlag(field, "negative_value", "warning", {"raw": parsed}))


def _decimal_rejected(value: Any) -> bool:
    if isinstance(value, bool) or isinstance(value, float):
        return True
    if isinstance(value, Decimal | int):
        return False
    if isinstance(value, str):
        try:
            Decimal(value.strip())
        except InvalidOperation:
            return True
        return False
    return True


def _flag(field: str, code: str, severity: str, value: Any) -> QualityFlag:
    return QualityFlag(field, code, severity, {"raw": _jsonable(value)})


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, str | int) and not isinstance(value, bool):
        return value
    return str(value)
