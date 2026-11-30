"""Conservative point-in-time signal backtest using explicit fill costs."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal


@dataclass(frozen=True)
class BacktestObservation:
    token_address: str
    captured_at: datetime
    price_usd: Decimal | None
    signal: str
    pair_address: str | None = None


@dataclass(frozen=True)
class BacktestConfig:
    sol_usd_price: Decimal
    position_size_sol: Decimal = Decimal("0.05")
    horizon: timedelta = timedelta(minutes=15)
    max_exit_delay: timedelta = timedelta(minutes=5)
    fee_bps_per_side: Decimal = Decimal("100")
    slippage_bps_per_side: Decimal = Decimal("100")


@dataclass(frozen=True)
class BacktestTrade:
    token_address: str
    pair_address: str | None
    entry_at: datetime
    exit_at: datetime
    entry_price_usd: Decimal
    exit_price_usd: Decimal
    notional_usd: Decimal
    fees_usd: Decimal
    slippage_usd: Decimal
    net_pnl_usd: Decimal
    net_return_pct: Decimal


@dataclass(frozen=True)
class BacktestResult:
    trades: tuple[BacktestTrade, ...]
    skipped: int
    initial_capital_usd: Decimal
    net_pnl_usd: Decimal
    return_pct: Decimal
    win_rate_pct: Decimal
    skipped_invalid_entry: int
    skipped_missing_exit: int
    skipped_no_capital: int
    ignored_while_open: int
    max_realized_drawdown_pct: Decimal


def run_backtest(observations: list[BacktestObservation], config: BacktestConfig) -> BacktestResult:
    """Use only observations at/after each signal and its fixed exit horizon.

    A single 0.05 SOL notional is simulated at a time. Missing/future exit data
    does not create a fill. Fees and slippage apply independently on both sides.
    """
    if config.sol_usd_price <= 0 or config.position_size_sol <= 0 or config.horizon <= timedelta(0):
        raise ValueError("capital, SOL price, and horizon must be positive")
    if config.max_exit_delay < timedelta(0):
        raise ValueError("max_exit_delay must be nonnegative")
    if not (Decimal(0) <= config.fee_bps_per_side <= Decimal(10000)):
        raise ValueError("fee_bps_per_side must be between 0 and 10000")
    if not (Decimal(0) <= config.slippage_bps_per_side < Decimal(10000)):
        raise ValueError("slippage_bps_per_side must be between 0 and 10000")
    ordered = sorted(observations, key=lambda row: row.captured_at)
    initial = config.position_size_sol * config.sol_usd_price
    fee_rate = config.fee_bps_per_side / Decimal(10000)
    target_notional = initial / (Decimal(1) + fee_rate)
    slip_rate = config.slippage_bps_per_side / Decimal(10000)
    trades: list[BacktestTrade] = []
    skipped = 0
    skipped_invalid_entry = 0
    skipped_missing_exit = 0
    skipped_no_capital = 0
    ignored_while_open = 0
    cash = initial
    peak_cash = initial
    max_drawdown = Decimal(0)
    available_at: datetime | None = None
    for index, entry in enumerate(ordered):
        if entry.signal != "BUY":
            continue
        if available_at is not None and entry.captured_at < available_at:
            ignored_while_open += 1
            continue
        if entry.price_usd is None or entry.price_usd <= 0:
            skipped += 1
            skipped_invalid_entry += 1
            continue
        notional = min(target_notional, cash / (Decimal(1) + fee_rate))
        if notional <= 0:
            skipped += 1
            skipped_no_capital += 1
            continue
        target = entry.captured_at + config.horizon
        exit_row = next(
            (
                row
                for row in ordered[index + 1 :]
                if row.token_address == entry.token_address
                and (entry.pair_address is None or row.pair_address == entry.pair_address)
                and row.captured_at >= target
                and row.captured_at <= target + config.max_exit_delay
                and row.price_usd is not None
                and row.price_usd > 0
            ),
            None,
        )
        if exit_row is None:
            skipped += 1
            skipped_missing_exit += 1
            continue
        buy_fill = entry.price_usd * (Decimal(1) + slip_rate)
        sell_fill = exit_row.price_usd * (Decimal(1) - slip_rate)
        quantity = notional / buy_fill
        gross = quantity * sell_fill - notional
        fees = (notional + quantity * sell_fill) * fee_rate
        slippage = quantity * (buy_fill - entry.price_usd + exit_row.price_usd - sell_fill)
        net = gross - fees
        trades.append(
            BacktestTrade(
                entry.token_address,
                entry.pair_address,
                entry.captured_at,
                exit_row.captured_at,
                entry.price_usd,
                exit_row.price_usd,
                notional,
                fees,
                slippage,
                net,
                net / notional * 100,
            )
        )
        cash += net
        peak_cash = max(peak_cash, cash)
        max_drawdown = max(max_drawdown, (peak_cash - cash) / peak_cash * 100)
        available_at = exit_row.captured_at
    pnl = sum((trade.net_pnl_usd for trade in trades), Decimal(0))
    wins = sum(trade.net_pnl_usd > 0 for trade in trades)
    return BacktestResult(
        tuple(trades),
        skipped,
        initial,
        pnl,
        (cash - initial) / initial * 100 if initial else Decimal(0),
        Decimal(wins) / Decimal(len(trades)) * 100 if trades else Decimal(0),
        skipped_invalid_entry,
        skipped_missing_exit,
        skipped_no_capital,
        ignored_while_open,
        max_drawdown,
    )
