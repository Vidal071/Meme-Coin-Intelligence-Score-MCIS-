"""In-memory paper ledger; it never submits or signs transactions."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4


@dataclass(frozen=True)
class PaperPosition:
    position_id: UUID
    token_address: str
    signal_id: str
    opened_at: datetime
    entry_price_usd: Decimal
    size_sol: Decimal
    sol_usd_price: Decimal
    fee_bps_per_side: Decimal


@dataclass(frozen=True)
class ClosedPaperTrade:
    position: PaperPosition
    closed_at: datetime
    exit_price_usd: Decimal
    fees_usd: Decimal
    net_pnl_usd: Decimal
    net_return_pct: Decimal


def open_paper_position(
    *,
    token_address: str,
    signal_id: str,
    decision: str,
    score: int | None,
    entry_price_usd: Decimal,
    sol_usd_price: Decimal,
    size_sol: Decimal = Decimal("0.05"),
    fee_bps_per_side: Decimal = Decimal("100"),
    opened_at: datetime | None = None,
) -> PaperPosition:
    if decision != "BUY" or score is None or score < 85:
        raise ValueError("paper entry requires a BUY signal with score >= 85")
    if entry_price_usd <= 0 or sol_usd_price <= 0 or size_sol <= 0 or size_sol > Decimal("0.05"):
        raise ValueError("price and size must be positive; size cannot exceed 0.05 SOL")
    if not Decimal(0) <= fee_bps_per_side <= Decimal(10000):
        raise ValueError("fee_bps_per_side must be between 0 and 10000")
    return PaperPosition(
        uuid4(),
        token_address,
        signal_id,
        opened_at or datetime.now(UTC),
        entry_price_usd,
        size_sol,
        sol_usd_price,
        fee_bps_per_side,
    )


def close_paper_position(
    position: PaperPosition,
    *,
    exit_price_usd: Decimal,
    closed_at: datetime | None = None,
) -> ClosedPaperTrade:
    if exit_price_usd <= 0:
        raise ValueError("exit price must be positive")
    if closed_at is not None and closed_at <= position.opened_at:
        raise ValueError("paper close must be later than paper open")
    notional = position.size_sol * position.sol_usd_price
    quantity = notional / position.entry_price_usd
    proceeds = quantity * exit_price_usd
    fees = (notional + proceeds) * position.fee_bps_per_side / Decimal(10000)
    pnl = proceeds - notional - fees
    return ClosedPaperTrade(
        position,
        closed_at or datetime.now(UTC),
        exit_price_usd,
        fees,
        pnl,
        pnl / notional * 100,
    )
