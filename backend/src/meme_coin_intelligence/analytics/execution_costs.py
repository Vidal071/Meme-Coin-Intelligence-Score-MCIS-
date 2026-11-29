"""Conservative round-trip cost estimate from manually observed execution quotes."""

from dataclasses import asdict, dataclass
from decimal import Decimal


@dataclass(frozen=True)
class ExecutionCostEstimate:
    buy_price_impact_bps: Decimal
    sell_price_impact_bps: Decimal
    round_trip_fee_bps: Decimal
    round_trip_network_cost_bps: Decimal
    estimated_round_trip_cost_bps: Decimal
    maximum_allowed_bps: Decimal
    passed: bool

    def as_dict(self) -> dict:
        return {key: str(value) if isinstance(value, Decimal) else value
                for key, value in asdict(self).items()}


def estimate_round_trip_cost(
    *,
    reference_price_usd: Decimal,
    sol_usd_price: Decimal,
    buy_size_sol: Decimal,
    buy_quote_tokens: Decimal,
    sell_quote_sol: Decimal,
    fee_bps_per_side: Decimal,
    network_cost_sol_per_side: Decimal,
    maximum_allowed_bps: Decimal,
) -> ExecutionCostEstimate:
    """Compare manual buy/sell quote outputs with spot-value outputs.

    Quote amounts must represent a buy and subsequent sell of the same size. Fee bps
    cover explicit platform/protocol fees not already reflected in quote outputs.
    Network cost includes per-side priority fees and MEV bribes supplied by the user.
    """
    if min(reference_price_usd, sol_usd_price, buy_size_sol, buy_quote_tokens,
           sell_quote_sol) <= 0:
        raise ValueError("prices, trade size, and quote outputs must be positive")
    if min(fee_bps_per_side, network_cost_sol_per_side, maximum_allowed_bps) < 0:
        raise ValueError("fees, network costs, and maximum allowed cost must be nonnegative")

    expected_tokens = buy_size_sol * sol_usd_price / reference_price_usd
    buy_impact = max(Decimal(0), (1 - buy_quote_tokens / expected_tokens) * 10_000)
    expected_sell_sol = buy_quote_tokens * reference_price_usd / sol_usd_price
    sell_impact = max(Decimal(0), (1 - sell_quote_sol / expected_sell_sol) * 10_000)
    round_trip_fees = fee_bps_per_side * 2
    round_trip_network = network_cost_sol_per_side * 2 / buy_size_sol * 10_000
    total = buy_impact + sell_impact + round_trip_fees + round_trip_network
    return ExecutionCostEstimate(
        buy_price_impact_bps=buy_impact,
        sell_price_impact_bps=sell_impact,
        round_trip_fee_bps=round_trip_fees,
        round_trip_network_cost_bps=round_trip_network,
        estimated_round_trip_cost_bps=total,
        maximum_allowed_bps=maximum_allowed_bps,
        passed=total <= maximum_allowed_bps,
    )
