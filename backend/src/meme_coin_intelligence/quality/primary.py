"""Choose the primary pair for one token.

Eligible pairs are those whose base token is the researched token.
NULL liquidity is unknown and never ranks as zero. A tie uses the rule
`base_liquidity_v1`, in this order:

1. highest known liquidity USD
2. highest known 24h volume; a NULL volume loses to any known volume
3. earliest known source timestamp; a NULL timestamp loses to a known one
4. lexicographically smallest pair address
"""

from dataclasses import dataclass
from decimal import Decimal

from meme_coin_intelligence.quality.observation import NormalizedPair, QualityFlag

PRIMARY_RULE = "base_liquidity_v1"
PRIMARY_RULE_V2 = "base_liquidity_v2"


@dataclass(frozen=True)
class PrimaryDecision:
    status: str
    reason: str
    pair_address: str | None
    rule: str = PRIMARY_RULE


def decision_flag(
    pair_address: str | None,
    decision: PrimaryDecision,
    *,
    field: str = "primary_pair",
) -> QualityFlag:
    if decision.status == "unresolved":
        code = "primary_unresolved"
    elif pair_address == decision.pair_address:
        code = "primary_selected"
    else:
        code = "primary_not_selected"
    return QualityFlag(
        field,
        code,
        "info",
        {
            "status": decision.status,
            "reason": decision.reason,
            "pair_address": decision.pair_address,
            "rule": decision.rule,
            "rule_version": "v1_audit" if field == "primary_pair_v1" else "v2",
        },
    )


def resolve_primary(token_address: str, pairs: list[NormalizedPair]) -> PrimaryDecision:
    eligible = [pair for pair in pairs if _eligible(pair, token_address)]
    if not eligible:
        return PrimaryDecision("unresolved", "no_base_pair", None)
    known = [pair for pair in eligible if pair.liquidity_usd is not None]
    if not known:
        return PrimaryDecision("unresolved", "liquidity_unknown", None)
    best_liquidity = max(_liquidity(pair) for pair in known)
    group = [pair for pair in known if pair.liquidity_usd == best_liquidity]
    reason = "highest_base_liquidity"
    if len(group) > 1:
        group = _prefer_max(group, _volume_24h)
        if len(group) == 1:
            reason = "tie_volume_24h"
    if len(group) > 1:
        group = _prefer_min(group, _source_timestamp)
        if len(group) == 1:
            reason = "tie_source_timestamp"
    if len(group) > 1:
        group = [min(group, key=lambda pair: pair.pair_address or "")]
        reason = "tie_pair_address"
    return PrimaryDecision("selected", reason, group[0].pair_address, PRIMARY_RULE)


def resolve_primary_v2(token_address: str, pairs: list[NormalizedPair]) -> PrimaryDecision:
    """`base_liquidity_v1`, plus a sole base pair even when liquidity is NULL.

    More than one base pair whose liquidity is entirely NULL stays unresolved.
    """
    eligible = [pair for pair in pairs if _eligible(pair, token_address)]
    if not eligible:
        return PrimaryDecision("unresolved", "no_base_pair", None, PRIMARY_RULE_V2)
    if len(eligible) == 1:
        return PrimaryDecision(
            "selected",
            "sole_base_pair",
            eligible[0].pair_address,
            PRIMARY_RULE_V2,
        )
    ranked = resolve_primary(token_address, eligible)
    return PrimaryDecision(ranked.status, ranked.reason, ranked.pair_address, PRIMARY_RULE_V2)


def _eligible(pair: NormalizedPair, token_address: str) -> bool:
    return bool(
        pair.chain
        and pair.pair_address
        and pair.dex_id
        and pair.base_address
        and pair.quote_address
        and pair.base_address == token_address
    )


def _prefer_max(group: list[NormalizedPair], key):
    known = [pair for pair in group if key(pair) is not None]
    if not known:
        return group
    best = max(known, key=key)
    best_value = key(best)
    return [pair for pair in known if key(pair) == best_value]


def _prefer_min(group: list[NormalizedPair], key):
    known = [pair for pair in group if key(pair) is not None]
    if not known:
        return group
    best = min(known, key=key)
    best_value = key(best)
    return [pair for pair in known if key(pair) == best_value]


def _liquidity(pair: NormalizedPair) -> Decimal:
    if pair.liquidity_usd is None:
        raise ValueError("liquidity ranking requires a known value")
    return pair.liquidity_usd


def _volume_24h(pair: NormalizedPair) -> Decimal | None:
    for window in pair.windows:
        if window.window == "24h":
            return window.volume
    return None


def _source_timestamp(pair: NormalizedPair):
    return pair.source_timestamp
