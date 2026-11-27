"""Turn one DEX Screener pair object into nullable research values."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from meme_coin_intelligence.collectors.addresses import is_valid_solana_address
from meme_coin_intelligence.quality.normalizer import parse_pair_created_at

_WINDOW_KEYS = {"m5": "5m", "h1": "1h", "h6": "6h", "h24": "24h"}
NORMALIZATION_VERSION = 1


@dataclass(frozen=True)
class MetricObservation:
    window: str
    price_change: Decimal | None
    volume: Decimal | None
    buys: int | None
    sells: int | None


@dataclass(frozen=True)
class QualityObservation:
    field: str
    flag_code: str
    severity: str
    details: dict[str, Any] | None


@dataclass(frozen=True)
class PairObservation:
    chain: str
    pair_address: str
    dex_id: str
    base_address: str
    quote_address: str
    researched_address: str
    price: Decimal | None
    liquidity: Decimal | None
    pair_created_at: datetime | None = None
    metrics: list[MetricObservation] = field(default_factory=list)
    flags: list[QualityObservation] = field(default_factory=list)


def normalize_pairs(payload: Any, researched_address: str) -> list[PairObservation]:
    observations: list[PairObservation] = []
    for item in _pair_objects(payload):
        observation = _one_pair(item, researched_address)
        if observation is not None:
            observations.append(observation)
    return observations


def _pair_objects(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("pairs", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def _one_pair(item: dict[str, Any], researched_address: str) -> PairObservation | None:
    chain = _text(item.get("chainId"))
    pair_address = _text(item.get("pairAddress"))
    dex_id = _text(item.get("dexId"))
    base = item.get("baseToken") if isinstance(item.get("baseToken"), dict) else {}
    quote = item.get("quoteToken") if isinstance(item.get("quoteToken"), dict) else {}
    base_address = _text(base.get("address"))
    quote_address = _text(quote.get("address"))
    if chain is None or chain.casefold() != "solana":
        return None
    if not all(
        is_valid_solana_address(value)
        for value in (pair_address, base_address, quote_address)
    ):
        return None
    if dex_id is None:
        return None
    if researched_address not in {base_address, quote_address}:
        return None
    price, price_flags = _price(item.get("priceUsd"))
    liquidity, liquidity_flags = _liquidity(item.get("liquidity"))
    metrics, metric_flags = _metrics(item)
    return PairObservation(
        chain="solana",
        pair_address=pair_address,
        dex_id=dex_id,
        base_address=base_address,
        quote_address=quote_address,
        researched_address=researched_address,
        price=price,
        liquidity=liquidity,
        pair_created_at=parse_pair_created_at(item.get("pairCreatedAt")),
        metrics=metrics,
        flags=[*price_flags, *liquidity_flags, *metric_flags],
    )


def _metrics(item: dict[str, Any]) -> tuple[list[MetricObservation], list[QualityObservation]]:
    volume = item.get("volume") if isinstance(item.get("volume"), dict) else {}
    change = item.get("priceChange") if isinstance(item.get("priceChange"), dict) else {}
    txns = item.get("txns") if isinstance(item.get("txns"), dict) else {}
    metrics: list[MetricObservation] = []
    flags: list[QualityObservation] = []
    present = set(volume) | set(change) | set(txns)
    for source_key, window in _WINDOW_KEYS.items():
        if source_key not in present:
            continue
        volume_value, volume_flag = _optional_decimal(volume.get(source_key), "volume")
        if volume_flag is not None:
            flags.append(volume_flag)
        txn = txns.get(source_key) if isinstance(txns.get(source_key), dict) else {}
        metrics.append(
            MetricObservation(
                window=window,
                price_change=_optional_decimal(change.get(source_key), "price_change")[0],
                volume=volume_value,
                buys=_optional_int(txn.get("buys")),
                sells=_optional_int(txn.get("sells")),
            )
        )
    return metrics, flags


def _price(value: Any) -> tuple[Decimal | None, list[QualityObservation]]:
    if value is None or value == "":
        return None, [_flag("price", "price_missing", "info", None)]
    number = _decimal(value)
    if number is None:
        return None, [_flag("price", "price_unparseable", "warning", {"raw": str(value)})]
    if number < 0:
        return number, [_flag("price", "price_negative", "warning", {"raw": str(number)})]
    if number == 0:
        return number, [_flag("price", "price_zero", "warning", None)]
    return number, []


def _liquidity(value: Any) -> tuple[Decimal | None, list[QualityObservation]]:
    if not isinstance(value, dict) or "usd" not in value or value.get("usd") is None:
        return None, [_flag("liquidity", "liquidity_missing", "info", None)]
    number = _decimal(value.get("usd"))
    if number is None:
        raw = str(value.get("usd"))
        return None, [_flag("liquidity", "liquidity_unparseable", "warning", {"raw": raw})]
    if number < 0:
        return number, [_flag("liquidity", "liquidity_negative", "warning", {"raw": str(number)})]
    if number == 0:
        return number, [_flag("liquidity", "liquidity_zero", "warning", None)]
    return number, []


def _optional_decimal(
    value: Any, field_name: str
) -> tuple[Decimal | None, QualityObservation | None]:
    if value is None:
        return None, None
    number = _decimal(value)
    if number is None:
        return None, _flag(field_name, f"{field_name}_unparseable", "warning", {"raw": str(value)})
    if field_name == "volume" and number < 0:
        return number, _flag(field_name, "volume_negative", "warning", {"raw": str(number)})
    return number, None


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool) or isinstance(value, float):
        return None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, str):
        try:
            return Decimal(value.strip())
        except InvalidOperation:
            return None
    return None


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if stripped == "" or stripped != value:
        return None
    return value


def _flag(
    field_name: str, code: str, severity: str, details: dict[str, Any] | None
) -> QualityObservation:
    return QualityObservation(field=field_name, flag_code=code, severity=severity, details=details)
