"""Deterministic MCIS scoring with explicit missing-data and risk-gate handling."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Literal

ScoreDecision = Literal["BUY", "WATCH", "REJECT"]
RiskStatus = Literal["PASS", "UNKNOWN", "REJECT"]


@dataclass(frozen=True)
class MCISInput:
    price_usd: Decimal | None
    liquidity_usd: Decimal | None
    volume_5m_usd: Decimal | None
    previous_volume_5m_usd: Decimal | None
    buys_5m: int | None
    sells_5m: int | None
    top10_holder_pct: Decimal | None = None
    mint_authority_revoked: bool | None = None
    freeze_authority_revoked: bool | None = None
    holder_risk_clear: bool | None = None
    liquidity_risk_clear: bool | None = None
    honeypot_detected: bool | None = None
    rug_indicator_detected: bool | None = None
    token_extensions_reviewed: bool | None = None
    market_fresh: bool = False
    entry_confirmed: bool = False
    execution_costs_ok: bool | None = None
    valid_token_and_pair: bool = True
    price_action_points: int | None = None


@dataclass(frozen=True)
class MCISResult:
    score: int | None
    decision: ScoreDecision
    risk_status: RiskStatus
    score_version: str
    components: dict[str, int | None]
    data_quality: str
    reasons: tuple[str, ...]
    warnings: tuple[str, ...]

    def as_dict(self) -> dict:
        result = asdict(self)
        result["reasons"] = list(self.reasons)
        result["warnings"] = list(self.warnings)
        return result


SCORE_VERSION = "mcis-hybrid-v2"
MIN_LIQUIDITY_USD = Decimal("5000")
MIN_5M_TXNS = 10


def evaluate_mcis(item: MCISInput) -> MCISResult:
    """Score observable features; never interpret missing risk evidence as safe."""
    reasons: list[str] = []
    warnings: list[str] = []
    components: dict[str, int | None] = {
        "liquidity": _liquidity(item.liquidity_usd),
        "momentum": _momentum(item.volume_5m_usd, item.previous_volume_5m_usd),
        "holders": _holders(item.top10_holder_pct),
        "security": _security_score(item),
        "buy_sell_pressure": _pressure(item.buys_5m, item.sells_5m),
        "price_action": _bounded(item.price_action_points, 10),
    }
    hard_reasons = _hard_risk_reasons(item)
    risk_status: RiskStatus = (
        "REJECT" if hard_reasons else ("PASS" if _security_complete(item) else "UNKNOWN")
    )
    reasons.extend(hard_reasons)
    missing = [key for key, value in components.items() if value is None]
    if not item.market_fresh:
        missing.append("fresh_market_data")
    if item.price_usd is None or item.price_usd <= 0:
        missing.append("valid_price_usd")
    if not _security_complete(item):
        missing.append("security_and_holder_data")
    if item.token_extensions_reviewed is not True:
        missing.append("token_2022_extension_review")
        if item.token_extensions_reviewed is False:
            warnings.append("token_2022_extensions_require_review")
    if missing:
        warnings.append("insufficient_data:" + ",".join(sorted(set(missing))))

    if hard_reasons:
        return _result(None, "REJECT", risk_status, components, "REJECTED", reasons, warnings)
    if not item.valid_token_and_pair:
        reasons.append("invalid_token_or_pair")
        return _result(None, "REJECT", "REJECT", components, "REJECTED", reasons, warnings)

    score: int | None = None
    complete = not missing
    if complete:
        score = sum(int(value) for value in components.values() if value is not None)
        if score < 50:
            decision: ScoreDecision = "REJECT"
            reasons.append("score_below_50")
        elif (
            score >= 85
            and item.market_fresh
            and item.entry_confirmed
            and item.execution_costs_ok is True
            and risk_status == "PASS"
            and (components["momentum"] or 0) >= 10
            and (components["buy_sell_pressure"] or 0) >= 6
            and (components["price_action"] or 0) >= 8
        ):
            decision = "BUY"
            reasons.append("score_at_least_85_with_entry_confirmation")
        else:
            decision = "WATCH"
            reasons.append("quality_or_entry_confirmation_not_sufficient_for_buy")
            if score >= 85 and item.execution_costs_ok is not True:
                warnings.append("execution_cost_assessment_missing_or_failed")
    else:
        decision = "WATCH"
        reasons.append("insufficient_data_no_buy_signal")
    return _result(
        score,
        decision,
        risk_status,
        components,
        "COMPLETE" if complete else "INCOMPLETE",
        reasons,
        warnings,
    )


def _result(score, decision, risk, components, quality, reasons, warnings) -> MCISResult:
    return MCISResult(
        score, decision, risk, SCORE_VERSION, components, quality, tuple(reasons), tuple(warnings)
    )


def _liquidity(value: Decimal | None) -> int | None:
    if value is None or value < 0:
        return None
    if value < 5000:
        return 0
    if value < 10000:
        return 5
    if value < 20000:
        return 10
    if value < 50000:
        return 15
    return 20


def _momentum(current: Decimal | None, previous: Decimal | None) -> int | None:
    if current is None or previous is None or current < 0 or previous < 0 or previous == 0:
        return None
    growth = current / previous - Decimal(1)
    return (
        20
        if growth >= Decimal("0.5")
        else 15
        if growth >= Decimal("0.2")
        else 10
        if growth >= 0
        else 5
    )


def _holders(top10: Decimal | None) -> int | None:
    if top10 is None or top10 < 0 or top10 > 100:
        return None
    return (
        0 if top10 > 50 else 5 if top10 >= 40 else 10 if top10 >= 30 else 15 if top10 >= 20 else 20
    )


def _security_score(item: MCISInput) -> int | None:
    checks = (
        item.mint_authority_revoked,
        item.freeze_authority_revoked,
        item.holder_risk_clear,
        item.liquidity_risk_clear,
    )
    if any(value is None for value in checks):
        return None
    return sum(5 for value in checks if value is True)


def _pressure(buys: int | None, sells: int | None) -> int | None:
    if buys is None or sells is None or buys < 0 or sells < 0 or buys + sells < MIN_5M_TXNS:
        return None
    return min(10, int(Decimal(buys) / Decimal(buys + sells) * 10))


def _bounded(value: int | None, maximum: int) -> int | None:
    return value if value is not None and 0 <= value <= maximum else None


def _security_complete(item: MCISInput) -> bool:
    return (
        item.top10_holder_pct is not None
        and _security_score(item) is not None
        and item.honeypot_detected is not None
        and item.rug_indicator_detected is not None
        and item.token_extensions_reviewed is True
    )


def _hard_risk_reasons(item: MCISInput) -> list[str]:
    reasons = []
    if item.honeypot_detected is True:
        reasons.append("honeypot_detected")
    if item.rug_indicator_detected is True:
        reasons.append("rug_indicator_detected")
    if item.mint_authority_revoked is False:
        reasons.append("mint_authority_active")
    if item.freeze_authority_revoked is False:
        reasons.append("freeze_authority_active")
    if item.holder_risk_clear is False:
        reasons.append("holder_risk_not_clear")
    if item.liquidity_risk_clear is False:
        reasons.append("liquidity_risk_not_clear")
    if (
        item.market_fresh
        and item.liquidity_usd is not None
        and item.liquidity_usd >= 0
        and item.liquidity_usd < MIN_LIQUIDITY_USD
    ):
        reasons.append("liquidity_below_minimum")
    return reasons
