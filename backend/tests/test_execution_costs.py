from decimal import Decimal

import pytest

from meme_coin_intelligence.analytics.execution_costs import estimate_round_trip_cost


def _estimate(**changes):
    inputs = {
        "reference_price_usd": Decimal("2"),
        "sol_usd_price": Decimal("100"),
        "buy_size_sol": Decimal("0.1"),
        "buy_quote_tokens": Decimal("5"),
        "sell_quote_sol": Decimal("0.099"),
        "fee_bps_per_side": Decimal("100"),
        "network_cost_sol_per_side": Decimal("0"),
        "maximum_allowed_bps": Decimal("300"),
    }
    inputs.update(changes)
    return estimate_round_trip_cost(**inputs)


def test_round_trip_estimate_includes_impacts_fees_and_threshold() -> None:
    result = _estimate()
    assert result.buy_price_impact_bps == 0
    assert result.sell_price_impact_bps == Decimal("100.00")
    assert result.round_trip_fee_bps == 200
    assert result.round_trip_network_cost_bps == 0
    assert result.estimated_round_trip_cost_bps == Decimal("300.00")
    assert result.passed is True


def test_network_cost_is_scaled_to_trade_size_and_can_fail_limit() -> None:
    result = _estimate(
        network_cost_sol_per_side=Decimal("0.001"), maximum_allowed_bps=Decimal("400")
    )
    assert result.round_trip_network_cost_bps == 200
    assert result.estimated_round_trip_cost_bps == Decimal("500.00")
    assert result.passed is False


def test_nonpositive_market_values_and_negative_costs_are_rejected() -> None:
    with pytest.raises(ValueError, match="must be positive"):
        _estimate(buy_quote_tokens=Decimal(0))
    with pytest.raises(ValueError, match="nonnegative"):
        _estimate(fee_bps_per_side=Decimal(-1))
