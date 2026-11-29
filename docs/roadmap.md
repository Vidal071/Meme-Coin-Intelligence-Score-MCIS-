# Development roadmap and current state

Last implementation review: 2026-11-29.

## Delivered

### Foundation and Solana market collection

- Git baseline and Python package layout.
- Docker Compose PostgreSQL 16 on host port 5433; databases `meme_intel` and `meme_intel_test`.
- Alembic revisions through `0013_execution_cost_checks` (applied to both application and test databases).
- DEX Screener profile and pair collection, retry/rate limiting, normalization, quality flags, primary-pair history, and worker scheduler.
- Read-only health, collector operations, and MCIS ranking APIs.

### MCIS v2, research signals, and evaluation

- Deterministic weighted score (0–100), separate hard-risk gate, model versioning, ranking order, and `BUY` / `WATCH` / `REJECT` output.
- Append-only evaluations tied to source snapshots.
- Point-in-time backtest with one position at a time, 0.05 SOL initial capital, and explicit SOL/USD, horizon, fee, and slippage assumptions.
- Admin-protected paper ledger with a 0.05 SOL position cap, later same-pair snapshot fills, fee accounting, PnL, and state-event history.
- Human-operated Axiom handoff instructions. No wallet or live-order integration.

The active collector supplies market data, optional capped Helius holder and parsed mint-authority evidence, optional RugCheck summary evidence, and optional GeckoTerminal minute candles. Verified active mint/freeze authorities feed the existing hard-reject gate; other provider scores and risk labels remain separate from MCIS scoring. Candle data is stored append-only. Ranking derives price-action points from two complete, adjacent, closed 5-minute bars built from fresh 1-minute candles, and exposes the reason and entry-confirmation state. Missing, malformed, stale, or gapped candles leave the component unknown. Parsed Token-2022 extension names are exposed separately. Metadata/group extensions are informational in the MVP; any other extension or incomplete list blocks security `PASS` and keeps the signal at `WATCH` for manual review. Holder concentration also remains evidence only because trusted pool, burn, escrow, and program-wallet labels are unavailable. Operators can submit a manual Axiom quote check for a snapshot; the estimated round-trip cost and quote assumptions are stored append-only, and a fresh passing check for the same snapshot is required for `BUY`. It does not authorize any trade. Buyer-wallet uniqueness remains unavailable. Paper entry requires complete evidence and stays unavailable until those inputs exist.

## Next priorities

The pending discovery-latency report measures first stored observation against the provider's pair creation time. It does not establish coverage of all newly created pairs; that requires an independent time-stamped reference feed and a matched denominator.

1. Gather manual quote checks and observed Axiom fills to calibrate fee/slippage assumptions and execution eligibility.
2. Review a sufficiently large frozen sample of backtests, including cost sensitivity and drawdown, before treating `BUY` as useful.
3. Build a dashboard after the API contracts and research metrics stabilize.

## Verification baseline

The project test suite uses `meme_intel_test`. At the latest complete implementation run, 158 tests passed and Ruff checks passed. Both local databases are at migration `0013`, and Alembic reported no schema drift after the execution-cost evidence schema was applied. Provider scans remain opt-in; unknown inputs stay unknown.

## Operating defaults

| Setting | Current value |
| --- | --- |
| Collector interval | 300 seconds by default |
| Pair batch size | 30 addresses |
| Profile request budget | 50/minute |
| Pair request budget | 240/minute |
| Fresh market window | 900 seconds |
| Collector processes | 1; the limiter is process-local |

The collector discovers from promoted token profiles, which is biased toward tokens that published a profile. A new-pair or chain-event discovery source remains a separate research task.
