"""Documented venue types, common quote mints, and pair-age flags.

DEX Screener returns `dexId` as an opaque string. These meanings were read
on 2026-11-04:

- `pumpfun` is the Pump bonding curve
  (https://github.com/pump-fun/pump-public-docs/blob/main/docs/PUMP_PROGRAM_README.md).
- `pumpswap` is PumpSwap, the AMM a completed Pump curve migrates to
  (same document).
- `meteoradbc` is Meteora Dynamic Bonding Curve
  (https://docs.meteora.ag/core-products/dbc/what-is-dbc).

A `dex_id` that is not in this mapping stays `unknown`. `raydium` is intentionally
absent: Raydium has more than one pool type, and this `dexId` has not been
verified as a single type.

Common quote mints, same date:

- wrapped SOL `So11111111111111111111111111111111111111112`,
  Solana Token Program native mint
  (https://solana.com/docs/tokens/basics/sync-native)
- USDC `EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v`,
  Circle Solana mainnet
  (https://developers.circle.com/stablecoins/usdc-contract-addresses)
- USDT `Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB`,
  Tether Solana mint
  (https://tether.to/en/supported-protocols/)
"""

from collections.abc import Mapping
from datetime import datetime, timedelta

from meme_coin_intelligence.quality.observation import QualityFlag

DOCUMENTED_PAIR_TYPES: dict[str, str] = {
    "pumpfun": "bonding_curve",
    "meteoradbc": "bonding_curve",
    "pumpswap": "amm",
}

COMMON_QUOTE_ADDRESSES: tuple[str, ...] = (
    "So11111111111111111111111111111111111111112",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
)

WINDOW_LENGTHS: dict[str, timedelta] = {
    "5m": timedelta(minutes=5),
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
    "24h": timedelta(hours=24),
}

_PAIR_TYPE_VALUES = frozenset({"bonding_curve", "amm"})


def pair_type_for(dex_id: str, mapping: Mapping[str, str] | None = None) -> str:
    source = DOCUMENTED_PAIR_TYPES if mapping is None else mapping
    folded = {key.casefold(): value for key, value in source.items()}
    value = folded.get(dex_id.casefold())
    if value in _PAIR_TYPE_VALUES:
        return value
    return "unknown"


def uncommon_quote_flag(
    quote_address: str | None,
    common_quotes: tuple[str, ...] | list[str] | None = None,
) -> QualityFlag | None:
    if quote_address is None:
        return None
    allowed = COMMON_QUOTE_ADDRESSES if common_quotes is None else tuple(common_quotes)
    if quote_address in allowed:
        return None
    return QualityFlag(
        "quote_address",
        "uncommon_quote_asset",
        "info",
        {"quote_address": quote_address},
    )


def window_age_flags(
    pair_created_at: datetime | None,
    captured_at: datetime,
) -> list[QualityFlag]:
    """Flag windows longer than the pair age. Metric values are not involved."""
    if pair_created_at is None:
        return []
    age = captured_at - pair_created_at
    flags: list[QualityFlag] = []
    for window, length in WINDOW_LENGTHS.items():
        if length > age:
            flags.append(
                QualityFlag(
                    window,
                    "window_exceeds_pair_age",
                    "info",
                    {
                        "window": window,
                        "pair_created_at": pair_created_at.isoformat(),
                    },
                )
            )
    return flags
