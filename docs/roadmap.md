# Development roadmap and current state

Last implementation review: 2026-11-28.

## Delivered

### Foundation and Solana market collection

- Git baseline and Python package layout.
- Docker Compose PostgreSQL 16 on host port 5433; databases `meme_intel` and `meme_intel_test`.
- Alembic revisions through `0010_mcis_paper_trading`.
- DEX Screener profile and pair collection, retry/rate limiting, normalization, quality flags, primary-pair history, and worker scheduler.
- Read-only health, collector operations, and MCIS ranking APIs.

### MCIS v1, research signals, and evaluation

- Deterministic weighted score (0–100), separate hard-risk gate, model versioning, ranking order, and `BUY` / `WATCH` / `REJECT` output.
- Append-only evaluations tied to source snapshots.
- Point-in-time backtest with one position at a time, 0.05 SOL initial capital, and explicit SOL/USD, horizon, fee, and slippage assumptions.
- Admin-protected paper ledger with a 0.05 SOL position cap, later same-pair snapshot fills, fee accounting, PnL, and state-event history.
- Human-operated Axiom handoff instructions. No wallet or live-order integration.

The active collector supplies market data, optional capped Helius holder and parsed mint-authority evidence, and optional RugCheck summary evidence. Provider scores and risk labels are displayed separately and do not yet change MCIS scoring or risk gates. Approved holder exclusions, Token-2022 extension policy, candle structure, buyer uniqueness, and round-trip price impact remain incomplete. Scores therefore remain null and signals remain `WATCH` unless fresh data supports a hard `REJECT`. Paper entry requires complete evidence and stays unavailable until those inputs exist.

## Next priorities

1. Add and validate independent Solana security and holder data sources. Persist provider, observation time, raw response, and quality state; unknown results must remain unknown.
2. Add point-in-time 1m/5m candle or trade features for price structure, entry confirmation, and exit research. Verify provider rate limits before integration.
3. Add an explicit execution-cost/price-impact estimate for the capped 0.05 SOL simulation, then calibrate fee and slippage assumptions against observed Axiom fills.
4. Review a sufficiently large frozen sample of backtests, including cost sensitivity and drawdown, before treating `BUY` as useful.
5. Build a dashboard after the API contracts and research metrics stabilize.

## Verification baseline

The project test suite uses `meme_intel_test`. At the last implementation run, all 101 tests passed, Ruff checks passed, and Alembic reported no schema drift. The local FastAPI ranking endpoint returned 330 Solana tokens; no complete scores were available because holder, security, and entry evidence is not yet collected.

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
