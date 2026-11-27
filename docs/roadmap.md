# Development roadmap and current state

Last implementation review: 2026-11-28.

## Delivered

### Foundation and Solana market collection

- Git baseline and Python package layout.
- Docker Compose PostgreSQL 16 on host port 5433; databases `meme_intel` and `meme_intel_test`.
- Alembic revisions through `0011_token_security_evidence` (applied to both application and test databases).
- DEX Screener profile and pair collection, retry/rate limiting, normalization, quality flags, primary-pair history, and worker scheduler.
- Read-only health, collector operations, and MCIS ranking APIs.

### MCIS v1, research signals, and evaluation

- Deterministic weighted score (0–100), separate hard-risk gate, model versioning, ranking order, and `BUY` / `WATCH` / `REJECT` output.
- Append-only evaluations tied to source snapshots.
- Point-in-time backtest with one position at a time, 0.05 SOL initial capital, and explicit SOL/USD, horizon, fee, and slippage assumptions.
- Admin-protected paper ledger with a 0.05 SOL position cap, later same-pair snapshot fills, fee accounting, PnL, and state-event history.
- Human-operated Axiom handoff instructions. No wallet or live-order integration.

The active collector supplies market data, optional capped Helius holder and parsed mint-authority evidence, and optional RugCheck summary evidence. Verified active mint/freeze authorities feed the existing hard-reject gate; other provider scores and risk labels remain separate from MCIS scoring. A GeckoTerminal OHLCV client is implemented but not yet wired to collection or scoring. Approved holder exclusions, Token-2022 extension policy, candle structure, buyer uniqueness, and round-trip price impact remain incomplete. Scores therefore remain null and signals remain `WATCH` unless fresh data supports a hard `REJECT`. Paper entry requires complete evidence and stays unavailable until those inputs exist.

## Next priorities

1. Wire the capped GeckoTerminal client to append-only candle persistence, then derive point-in-time 1m/5m structure and entry-confirmation features.
2. Define Token-2022 extension and holder-exclusion policies before treating security or holder evidence as complete.
3. Add an explicit execution-cost/price-impact estimate for the capped 0.05 SOL simulation, then calibrate fee and slippage assumptions against observed Axiom fills.
4. Review a sufficiently large frozen sample of backtests, including cost sensitivity and drawdown, before treating `BUY` as useful.
5. Build a dashboard after the API contracts and research metrics stabilize.

## Verification baseline

The project test suite uses `meme_intel_test`. At the last complete implementation run, 131 tests passed and Ruff checks passed. Both local databases are at migration `0011`, and Alembic reported no schema drift in the application database. Provider scans remain opt-in; unknown inputs stay unknown.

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
