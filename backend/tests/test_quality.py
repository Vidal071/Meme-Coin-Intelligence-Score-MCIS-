"""Normalization, quality flags, and primary-pair selection."""

import copy
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from tests.solana_keys import address_for

from meme_coin_intelligence.quality.checker import check_pair
from meme_coin_intelligence.quality.market_context import (
    COMMON_QUOTE_ADDRESSES,
    DOCUMENTED_PAIR_TYPES,
    pair_type_for,
    uncommon_quote_flag,
    window_age_flags,
)
from meme_coin_intelligence.quality.normalizer import normalize_pair
from meme_coin_intelligence.quality.observation import NORMALIZATION_VERSION
from meme_coin_intelligence.quality.primary import resolve_primary, resolve_primary_v2

TOKEN = address_for(11)
QUOTE = address_for(12)
PAIR = address_for(13)
EVALUATED = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
CAPTURED = EVALUATED - timedelta(seconds=5)
MAX_AGE = timedelta(seconds=900)


def test_missing_fields_stay_null() -> None:
    raw = _identity(PAIR, TOKEN, QUOTE)
    observed = normalize_pair(raw)
    flags = _check(raw)

    assert observed.normalization_version == NORMALIZATION_VERSION
    assert observed.pair_address == PAIR
    assert observed.base_address == TOKEN
    assert observed.quote_address == QUOTE
    assert observed.dex_id == "raydium"
    assert observed.price is None
    assert observed.liquidity_usd is None
    assert observed.url is None
    assert observed.source_timestamp is None
    assert [window.window for window in observed.windows] == ["5m", "1h", "6h", "24h"]
    assert all(window.volume is None for window in observed.windows)
    assert all(window.buys is None for window in observed.windows)
    assert all(window.sells is None for window in observed.windows)
    assert all(window.price_change is None for window in observed.windows)
    assert _codes(flags, "price") == {"missing"}
    assert _codes(flags, "liquidity") == {"missing"}
    assert _codes(flags, "source_timestamp") == {"missing"}
    assert not any(flag.flag_code in {"zero_value", "negative_value"} for flag in flags)


def test_wrong_types_do_not_change_the_raw_payload() -> None:
    raw = _identity(PAIR, TOKEN, QUOTE)
    raw.update(
        {
            "priceUsd": {"amount": 1},
            "liquidity": {"usd": "not-a-number"},
            "volume": {"h24": ["x"]},
            "priceChange": {"h24": {"pct": 1}},
            "txns": {"h24": {"buys": "2", "sells": 1.5}},
            "url": 12,
            "pairCreatedAt": "yesterday",
        }
    )
    original = copy.deepcopy(raw)
    observed = normalize_pair(raw)
    flags = _check(raw)

    assert raw == original
    assert observed.price is None
    assert observed.liquidity_usd is None
    assert observed.url is None
    assert observed.source_timestamp is None
    hour = observed.windows[-1]
    assert hour.volume is None
    assert hour.buys is None
    assert hour.sells is None
    assert hour.price_change is None
    assert _codes(flags, "price") == {"type_mismatch"}
    assert _codes(flags, "liquidity") == {"type_mismatch"}
    assert _codes(flags, "volume_24h") == {"type_mismatch"}
    assert _codes(flags, "buys_24h") == {"type_mismatch"}
    assert _codes(flags, "sells_24h") == {"type_mismatch"}
    assert _codes(flags, "price_change_24h") == {"type_mismatch"}
    assert _codes(flags, "url") == {"type_mismatch"}
    assert _codes(flags, "source_timestamp") == {"type_mismatch"}


def test_null_zero_and_negative_stay_distinct() -> None:
    missing = normalize_pair(_identity(PAIR, TOKEN, QUOTE))
    zero_raw = _market(PAIR, TOKEN, QUOTE, price="0", liquidity=0, volume=0, buys=0, sells=0)
    zero = normalize_pair(zero_raw)
    negative_raw = _market(
        address_for(14), TOKEN, QUOTE, price="-1.25", liquidity=-4, volume=-8, buys=-3, sells=-1
    )
    original = copy.deepcopy(negative_raw)
    negative = normalize_pair(negative_raw)
    negative_flags = _check(negative_raw)

    assert missing.price is None
    assert zero.price == Decimal("0")
    assert zero.liquidity_usd == Decimal("0")
    assert zero.windows[-1].volume == Decimal("0")
    assert negative.price == Decimal("-1.25")
    assert negative.liquidity_usd == Decimal("-4")
    assert negative.windows[-1].volume == Decimal("-8")
    assert negative.windows[-1].buys == -3
    assert negative.windows[-1].sells == -1
    assert negative_raw == original
    assert _codes(_check(zero_raw), "price") == {"zero_value"}
    assert _codes(_check(zero_raw), "liquidity") == {"zero_value"}
    assert _codes(_check(zero_raw), "volume_24h") == {"zero_value"}
    assert "zero_value" not in _codes(_check(zero_raw), "buys_24h")
    assert _codes(negative_flags, "price") == {"negative_value"}
    assert _codes(negative_flags, "liquidity") == {"negative_value"}
    assert _codes(negative_flags, "volume_24h") == {"negative_value"}
    assert _codes(negative_flags, "buys_24h") == {"negative_value"}
    assert negative_flags[0].details is not None


def test_negative_price_change_is_a_decline() -> None:
    raw = _market(PAIR, TOKEN, QUOTE, price="1", liquidity=5, volume=2, buys=1, sells=1)
    raw["priceChange"] = {"h24": "-12.5"}
    observed = normalize_pair(raw)

    assert observed.windows[-1].price_change == Decimal("-12.5")
    assert "negative_value" not in _codes(_check(raw), "price_change_24h")


def test_future_timestamp_is_kept_and_flagged() -> None:
    raw = _market(PAIR, TOKEN, QUOTE, price="1", liquidity=5, volume=2, buys=1, sells=1)
    raw["pairCreatedAt"] = 4_102_444_800_000
    observed = normalize_pair(raw)
    flags = _check(raw)

    assert observed.source_timestamp is not None
    assert observed.source_timestamp.year == 2100
    assert observed.source_timestamp > EVALUATED
    assert _codes(flags, "source_timestamp") == {"timestamp_future"}


def test_stale_snapshot_uses_captured_at() -> None:
    raw = _market(PAIR, TOKEN, QUOTE, price="1", liquidity=5, volume=2, buys=1, sells=1)
    raw["pairCreatedAt"] = 1_600_000_000_000
    fresh = check_pair(
        normalize_pair(raw),
        raw,
        captured_at=CAPTURED,
        evaluated_at=EVALUATED,
        max_age=MAX_AGE,
    )
    stale = check_pair(
        normalize_pair(raw),
        raw,
        captured_at=EVALUATED - timedelta(seconds=901),
        evaluated_at=EVALUATED,
        max_age=MAX_AGE,
    )

    assert "snapshot_stale" not in _codes(fresh, "captured_at")
    assert _codes(stale, "captured_at") == {"snapshot_stale"}
    assert normalize_pair(raw).source_timestamp == datetime.fromtimestamp(1_600_000_000, UTC)


def test_quote_side_pair_is_unresolved() -> None:
    reversed_pair = normalize_pair(_market(PAIR, QUOTE, TOKEN, price="1", liquidity=1_000_000))
    decision = resolve_primary(TOKEN, [reversed_pair])

    assert reversed_pair.base_address == QUOTE
    assert reversed_pair.quote_address == TOKEN
    assert decision.status == "unresolved"
    assert decision.reason == "no_base_pair"
    assert decision.pair_address is None


def test_quote_pair_does_not_outrank_a_base_pair() -> None:
    base = normalize_pair(_market(PAIR, TOKEN, QUOTE, price="1", liquidity=1))
    quote = normalize_pair(
        _market(address_for(15), QUOTE, TOKEN, price="1", liquidity=1_000_000)
    )
    decision = resolve_primary(TOKEN, [quote, base])

    assert decision.status == "selected"
    assert decision.reason == "highest_base_liquidity"
    assert decision.pair_address == PAIR


def test_all_null_liquidity_is_unresolved() -> None:
    first = normalize_pair(_identity(PAIR, TOKEN, QUOTE))
    second = normalize_pair(_identity(address_for(16), TOKEN, QUOTE))
    decision = resolve_primary(TOKEN, [first, second])

    assert first.liquidity_usd is None
    assert second.liquidity_usd is None
    assert decision.status == "unresolved"
    assert decision.reason == "liquidity_unknown"
    assert decision.pair_address is None


def test_zero_liquidity_beats_null() -> None:
    unknown = normalize_pair(_identity(PAIR, TOKEN, QUOTE))
    zero = normalize_pair(_market(address_for(17), TOKEN, QUOTE, liquidity=0))
    decision = resolve_primary(TOKEN, [unknown, zero])

    assert decision.status == "selected"
    assert decision.reason == "highest_base_liquidity"
    assert decision.pair_address == address_for(17)


def test_liquidity_tie_uses_highest_known_volume() -> None:
    left, right = sorted((address_for(21), address_for(22)))
    low_volume = normalize_pair(_market(left, TOKEN, QUOTE, liquidity=10, volume=1))
    high_volume = normalize_pair(_market(right, TOKEN, QUOTE, liquidity=10, volume=9))
    decision = resolve_primary(TOKEN, [low_volume, high_volume])

    assert decision.status == "selected"
    assert decision.reason == "tie_volume_24h"
    assert decision.pair_address == right


def test_liquidity_tie_uses_pair_address_when_volume_is_null() -> None:
    left, right = sorted((address_for(31), address_for(32)))
    earlier = datetime(2024, 1, 2, tzinfo=UTC)
    later = datetime(2024, 6, 1, tzinfo=UTC)
    no_volume_left = normalize_pair(_market(left, TOKEN, QUOTE, liquidity=10))
    no_volume_right = normalize_pair(_market(right, TOKEN, QUOTE, liquidity=10))
    address_decision = resolve_primary(TOKEN, [no_volume_right, no_volume_left])
    older = normalize_pair(_market(left, TOKEN, QUOTE, liquidity=10, volume=4, created_at=later))
    newer = normalize_pair(_market(right, TOKEN, QUOTE, liquidity=10, volume=4, created_at=earlier))
    time_decision = resolve_primary(TOKEN, [older, newer])

    assert address_decision.reason == "tie_pair_address"
    assert address_decision.pair_address == left
    assert time_decision.reason == "tie_source_timestamp"
    assert time_decision.pair_address == right


def test_unknown_dex_id_stays_unknown() -> None:
    assert pair_type_for("pumpfun") == "bonding_curve"
    assert pair_type_for("meteoradbc") == "bonding_curve"
    assert pair_type_for("pumpswap") == "amm"
    assert pair_type_for("raydium") == "unknown"
    assert "raydium" not in DOCUMENTED_PAIR_TYPES
    assert pair_type_for("not-a-venue", {"pumpfun": "amm"}) == "unknown"


def test_sole_base_pair_is_selected_when_liquidity_is_null() -> None:
    only = normalize_pair(_identity(PAIR, TOKEN, QUOTE))
    decision = resolve_primary_v2(TOKEN, [only])
    legacy = resolve_primary(TOKEN, [only])

    assert only.liquidity_usd is None
    assert decision.status == "selected"
    assert decision.reason == "sole_base_pair"
    assert decision.pair_address == PAIR
    assert decision.rule == "base_liquidity_v2"
    assert legacy.status == "unresolved"
    assert legacy.reason == "liquidity_unknown"
    assert legacy.rule == "base_liquidity_v1"


def test_two_null_liquidity_base_pairs_stay_unresolved_under_v2() -> None:
    first = normalize_pair(_identity(PAIR, TOKEN, QUOTE))
    second = normalize_pair(_identity(address_for(16), TOKEN, QUOTE))
    decision = resolve_primary_v2(TOKEN, [first, second])

    assert decision.status == "unresolved"
    assert decision.reason == "liquidity_unknown"
    assert decision.pair_address is None
    assert decision.rule == "base_liquidity_v2"


def test_window_longer_than_pair_age_is_flagged_without_changing_metrics() -> None:
    created = CAPTURED - timedelta(minutes=10)
    raw = _market(PAIR, TOKEN, QUOTE, volume=12, created_at=created)
    pair = normalize_pair(raw)
    before = [(window.window, window.volume) for window in pair.windows]
    flags = window_age_flags(pair.source_timestamp, CAPTURED)

    assert [(window.window, window.volume) for window in pair.windows] == before
    assert {flag.field for flag in flags} == {"1h", "6h", "24h"}
    assert {flag.flag_code for flag in flags} == {"window_exceeds_pair_age"}
    assert next(window.volume for window in pair.windows if window.window == "24h") == Decimal(12)


def test_uncommon_quote_is_flagged_and_a_documented_quote_is_not() -> None:
    flagged = uncommon_quote_flag(QUOTE)
    assert flagged is not None
    assert flagged.flag_code == "uncommon_quote_asset"
    assert uncommon_quote_flag(COMMON_QUOTE_ADDRESSES[0]) is None


def _check(raw: dict) -> list:
    return check_pair(
        normalize_pair(raw),
        raw,
        captured_at=CAPTURED,
        evaluated_at=EVALUATED,
        max_age=MAX_AGE,
    )


def _codes(flags: list, field: str) -> set[str]:
    return {flag.flag_code for flag in flags if flag.field == field}


def _identity(pair: str, base: str, quote: str) -> dict:
    return {
        "chainId": "solana",
        "pairAddress": pair,
        "dexId": "raydium",
        "baseToken": {"address": base},
        "quoteToken": {"address": quote},
    }


def _market(
    pair: str,
    base: str,
    quote: str,
    *,
    price: str = "1",
    liquidity: int | None = 10,
    volume: int | None = None,
    buys: int | None = None,
    sells: int | None = None,
    created_at: datetime | None = None,
) -> dict:
    raw = _identity(pair, base, quote)
    raw["priceUsd"] = price
    raw["liquidity"] = {"usd": liquidity}
    raw["url"] = f"https://dexscreener.com/solana/{pair}"
    moment = created_at or datetime(2024, 1, 1, tzinfo=UTC)
    raw["pairCreatedAt"] = int(moment.timestamp() * 1000)
    if volume is not None or buys is not None or sells is not None:
        raw["volume"] = {"h24": volume}
        raw["txns"] = {"h24": {"buys": buys, "sells": sells}}
    return raw
