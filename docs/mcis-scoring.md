# MCIS scoring, ranking, and signals

## What the current version evaluates

`mcis-hybrid-v1` combines deterministic market scoring with a separate hard risk gate. The outputs are the quality score (0–100) and a research signal (`BUY`, `WATCH`, or `REJECT`). AI does not set scores or override risk checks.

| Component | Maximum | Current rule |
| --- | ---: | --- |
| Liquidity | 20 | `< $5,000: 0`; `< $10,000: 5`; `< $20,000: 10`; `< $50,000: 15`; otherwise 20 |
| Momentum | 20 | Current/prior 5m volume growth: `>=50%: 20`; `>=20%: 15`; nonnegative: 10; decline: 5 |
| Holder distribution | 20 | Top 10 share `>50%: 0`; `>=40%: 5`; `>=30%: 10`; `>=20%: 15`; otherwise 20 |
| Security | 20 | 5 points each for revoked mint authority, revoked freeze authority, clear holder-risk scan, and clear liquidity-risk scan |
| Buy/sell pressure | 10 | 5m buy transaction share multiplied by 10; needs at least 10 combined transactions |
| Price action | 10 | Requires separately derived 1m/5m structure: lower lows 0, sideways 3, higher low 6, higher high plus higher low 8, volume-confirmed breakout 10 |

The score is the sum of all six components. A positive USD price is also required. Missing data remains `NULL`; partial scores are not rescaled. A missing component or stale market snapshot yields `score: null`, `data_quality: INCOMPLETE`, and `WATCH` unless a hard rejection condition is present.

## Signal and hard-risk policy

- Invalid token/pair, active mint or freeze authority, detected honeypot, detected strong rug indicator, or fresh known liquidity below $5,000 produces `REJECT`.
- Incomplete evidence produces `WATCH`; unknown security evidence is never `PASS`.
- A complete score below 50 produces `REJECT`.
- Scores from 50 through 84 produce `WATCH`.
- A score of at least 85 can produce `BUY` only when security is `PASS`, market data is fresh, momentum is nonnegative, buy share is at least 60%, price action is at least 8/10, entry is confirmed, and the execution-cost check is explicitly true.

The collector stores RugCheck summary evidence and capped Helius holder and parsed mint-authority evidence when enabled. A complete finalized mint response feeds the existing hard gate: an active mint or freeze authority yields `REJECT`. Revoked authorities alone do not make security pass or produce an MCIS score. Unknown or unsupported formats stay `NULL`. Token-2022 extension policy, holder exclusions, candle structure, and a price-impact estimate are not yet governed by project policy. Current database evaluations remain incomplete and cannot emit `BUY`. The ranking endpoint exposes each evidence source separately from the score.

## API

- `GET /api/v1/mcis/rankings?limit=100` evaluates latest stored primary-pair snapshots and returns score, ranking order, signal, components, data quality, reasons, and warnings. It is read-only.
- `POST /api/v1/mcis/evaluate` persists an append-only evaluation per current token snapshot. It requires `X-Admin-Key` and does not call an external provider.
- `POST /api/v1/mcis/backtest` evaluates persisted point-in-time signals. It requires explicit SOL/USD, horizon, fee, and slippage assumptions, plus `X-Admin-Key`.

Model version is stored with each evaluation. The backtest selects the latest evaluation for each snapshot and version. A signal is considered available only after its evaluation timestamp; the paper fill uses the first later market snapshot, then exits at the first same-token snapshot at or after the configured horizon. If a signal has no later fill snapshot or exit, it is counted as skipped.

## Current limitations

RugCheck and Helius security/holder evidence are optional and capped. GeckoTerminal minute candles are also optional, capped, and stored separately; price-structure points and entry confirmation are not yet derived from them. Buyer-wallet uniqueness and execution-cost checks remain unavailable. The 15-minute market freshness limit comes from `SNAPSHOT_MAX_AGE_SECONDS`. Backtest fee and slippage inputs are assumptions, not verified Axiom fills. Calibrate them before interpreting strategy performance.
