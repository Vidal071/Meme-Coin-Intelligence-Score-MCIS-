from decimal import Decimal

import pytest

from meme_coin_intelligence.analytics.mcis import MCISInput, evaluate_mcis
from meme_coin_intelligence.analytics.ranking import RankedEvaluation, rank_evaluations


def _complete(**changes) -> MCISInput:
    values = dict(
        price_usd=Decimal("1"),
        liquidity_usd=Decimal("60000"),
        volume_5m_usd=Decimal("8000"),
        previous_volume_5m_usd=Decimal("5000"),
        buys_5m=80,
        sells_5m=40,
        top10_holder_pct=Decimal("25"),
        mint_authority_revoked=True,
        freeze_authority_revoked=True,
        holder_risk_clear=True,
        liquidity_risk_clear=True,
        honeypot_detected=False,
        rug_indicator_detected=False,
        token_extensions_reviewed=True,
        market_fresh=True,
        entry_confirmed=True,
        execution_costs_ok=True,
        price_action_points=8,
    )
    values.update(changes)
    return MCISInput(**values)


def test_complete_score_and_entry_confirmation_produce_buy() -> None:
    result = evaluate_mcis(_complete())
    assert result.score == 89
    assert result.decision == "BUY"
    assert result.risk_status == "PASS"
    assert sum(result.components.values()) == 89


def test_incomplete_security_evidence_never_scores_or_passes() -> None:
    result = evaluate_mcis(
        MCISInput(
            price_usd=Decimal("1"),
            liquidity_usd=Decimal("60000"),
            volume_5m_usd=Decimal("8000"),
            previous_volume_5m_usd=Decimal("5000"),
            buys_5m=80,
            sells_5m=40,
            market_fresh=True,
            entry_confirmed=True,
            price_action_points=8,
        )
    )
    assert result.score is None
    assert result.decision == "WATCH"
    assert result.risk_status == "UNKNOWN"
    assert result.data_quality == "INCOMPLETE"


def test_hard_risk_and_minimum_liquidity_reject() -> None:
    assert evaluate_mcis(_complete(honeypot_detected=True)).decision == "REJECT"
    assert evaluate_mcis(_complete(liquidity_usd=Decimal("4999"))).decision == "REJECT"
    assert evaluate_mcis(_complete(mint_authority_revoked=False)).decision == "REJECT"
    assert evaluate_mcis(_complete(freeze_authority_revoked=False)).decision == "REJECT"


@pytest.mark.parametrize("field", [
    "mint_authority_revoked", "freeze_authority_revoked",
    "holder_risk_clear", "liquidity_risk_clear", "top10_holder_pct",
])
def test_unknown_authority_lp_or_holder_never_buys(field: str) -> None:
    result = evaluate_mcis(_complete(**{field: None}))
    assert result.decision == "WATCH"
    assert result.risk_status == "UNKNOWN"


@pytest.mark.parametrize("field", ["holder_risk_clear", "liquidity_risk_clear"])
def test_confirmed_holder_or_lp_risk_rejects(field: str) -> None:
    result = evaluate_mcis(_complete(**{field: False}))
    assert result.decision == "REJECT"
    assert result.risk_status == "REJECT"

def test_stale_low_liquidity_is_unknown_not_current_hard_rejection() -> None:
    result = evaluate_mcis(_complete(liquidity_usd=Decimal("4999"), market_fresh=False))
    assert result.decision == "WATCH"
    assert result.score is None


def test_high_score_without_cost_confirmation_remains_watch() -> None:
    result = evaluate_mcis(_complete(execution_costs_ok=None))
    assert result.score == 89
    assert result.decision == "WATCH"
    assert "execution_cost_assessment_missing_or_failed" in result.warnings


def test_token_extensions_requiring_review_hold_security_and_signal_at_watch() -> None:
    result = evaluate_mcis(_complete(token_extensions_reviewed=False))
    assert result.score is None
    assert result.decision == "WATCH"
    assert result.risk_status == "UNKNOWN"
    assert "token_2022_extensions_require_review" in result.warnings


def test_unknown_token_extension_status_never_passes_security() -> None:
    result = evaluate_mcis(_complete(token_extensions_reviewed=None))
    assert result.score is None
    assert result.decision == "WATCH"
    assert result.risk_status == "UNKNOWN"


def test_zero_previous_volume_is_unknown_not_division_by_zero() -> None:
    result = evaluate_mcis(_complete(previous_volume_5m_usd=Decimal(0)))
    assert result.score is None
    assert result.decision == "WATCH"


def test_ranking_has_stable_signal_then_score_order() -> None:
    low = evaluate_mcis(_complete(liquidity_usd=Decimal("10000")))
    high = evaluate_mcis(_complete())
    incomplete = evaluate_mcis(_complete(top10_holder_pct=None))
    ranked = rank_evaluations(
        [
            RankedEvaluation("z", low),
            RankedEvaluation("b", incomplete),
            RankedEvaluation("a", high),
        ]
    )
    assert [item.token_address for item in ranked] == ["a", "z", "b"]
