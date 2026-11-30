# Paper trading and performance review

Paper trading is a research ledger. It does not create, sign, route, or submit a transaction. It accepts an entry only from a persisted MCIS evaluation with `BUY`, score at least 85, `risk_status=PASS`, complete data, and a fresh entry snapshot.

The paper account is limited to one open position of at most **0.05 SOL**. The market collector does not supply a trusted SOL/USD reference, so the operator supplies that assumption when opening a simulation. The operator also supplies the fee in basis points per side. Closing uses a later stored token snapshot and records both fills, fees, net USD PnL, and an append-only `OPENED` or `CLOSED` event.

Admin-protected endpoints:

- `POST /api/v1/paper-trading/open` with `evaluation_id`, a fresh `entry_snapshot_id` captured after the signal, `sol_usd_price`, `size_sol` (defaults to 0.05 and cannot exceed it), and `fee_bps_per_side`.
- `POST /api/v1/paper-trading/{trade_id}/close` with a later, fresh `exit_snapshot_id` for the same token.
- `GET /api/v1/paper-trading` for recorded positions and closed-trade PnL.

Historical research uses `POST /api/v1/mcis/backtest` with a fixed horizon (15 minutes by default), 0.05 SOL starting capital, and explicit per-side fees and slippage. It opens one position at a time, reserves the entry fee, and reduces position notional if the remaining balance falls. It does not model priority fees, MEV, partial fills, pool price impact, or SOL/USD movement while a position is open. Include these limits in any performance review.

An exit must have a valid same-pair snapshot between the target horizon and `max_exit_delay_minutes` afterward (default: 5 minutes). If none exists, the signal is counted as skipped, not held until a much later price appears. Report skipped signals alongside performance: missing exits can bias the measured returns toward tokens with surviving data.

The backtest response separates skipped signals into missing/invalid entry prices, missing exits within the allowed window, and insufficient capital. `ignored_while_position_open` counts BUY observations during another position and is excluded from `skipped`. `max_realized_drawdown_pct` uses closed-trade equity against its previous peak, including starting capital; it cannot measure intratrade drawdown or losses on tokens without a valid exit. Review these counts alongside trade count, return, and win rate before assessing a strategy.

The current collector lacks the risk and entry evidence needed to produce a qualifying BUY. Paper entries remain unavailable until those inputs are integrated and independently validated. Do not weaken the entry requirement to create sample trades.
