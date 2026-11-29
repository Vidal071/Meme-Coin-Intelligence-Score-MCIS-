# MCIS scoring, ranking, and signals

## What the current version evaluates

`mcis-hybrid-v2` combines deterministic market scoring with a separate hard risk gate. The outputs are the quality score (0–100) and a research signal (`BUY`, `WATCH`, or `REJECT`). AI does not set scores or override risk checks. The version bump records the added Token-2022 review and fresh execution-cost evidence gates; prior v1 evaluations remain unchanged.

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
- A score of at least 85 can produce `BUY` only when security is `PASS`, market data is fresh, momentum is nonnegative, buy share is at least 60%, price action is at least 8/10, entry is confirmed, and a fresh, passing execution-cost check is linked to the same market snapshot.

The collector stores RugCheck summary evidence and capped Helius holder and parsed mint-authority evidence when enabled. A complete finalized mint response feeds the existing hard gate: an active mint or freeze authority yields `REJECT`. Revoked authorities alone do not make security pass or produce an MCIS score. Unknown or unsupported formats stay `NULL`.

Holder concentration is evidence only. The Helius account scan aggregates token accounts by owner, but it currently includes pool, burn, escrow, and program wallets. Since no trusted labeling source is implemented, do not exclude any address and do not pass this percentage into MCIS holder scoring yet. This avoids silently treating unlabeled balances as circulating holder supply.

Token-2022 is recognized as a distinct token program, and a successfully parsed mint exposes its extension names as separate evidence. A missing `extensions` field in a parsed mint means an empty list in Agave's response format; an unparsed account, invalid entry, or unknown extension name remains incomplete. This evidence is exposed under `authority_evidence.token_2022_extensions`. For the MVP, metadata and group pointer/content extensions are treated as informational; any other known extension requires manual review. A required review or incomplete status keeps security `UNKNOWN` and the signal at `WATCH`; it does not trigger an automatic `REJECT`. This gate does not change the numeric score when complete scores are unavailable, and it cannot authorize `BUY`. See the [Solana Token Extensions documentation](https://solana.com/docs/tokens/extensions) and the [Agave parsed mint implementation](https://github.com/anza-xyz/agave/blob/master/account-decoder/src/parse_token.rs).

The ranking endpoint exposes provider evidence separately from the score. Candle structure uses two complete, adjacent, closed 5-minute bars made from fresh 1-minute candles. A lower low scores 0; sideways/unconfirmed structure scores 3; a higher low without a higher high scores 6; a higher high plus higher low scores 8; a close above the previous high with at least 1.5x previous bar volume scores 10 and confirms entry. Missing, stale, malformed, or gapped data remains `NULL`. Current database evaluations remain incomplete and cannot emit `BUY` while the remaining security and execution-cost checks are unknown.

## API

- `GET /api/v1/mcis/rankings?limit=100` evaluates latest stored primary-pair snapshots and returns score, ranking order, signal, components, data quality, reasons, and warnings. It is read-only.
- `POST /api/v1/mcis/evaluate` persists an append-only evaluation per current token snapshot. It requires `X-Admin-Key` and does not call an external provider.
- `POST /api/v1/mcis/backtest` evaluates persisted point-in-time signals. It requires explicit SOL/USD, horizon, fee, and slippage assumptions, plus `X-Admin-Key`.
- `POST /api/v1/mcis/execution-cost-check` compares manually entered Axiom buy/sell quote outputs with a fresh market snapshot price, adds explicit per-side fee and network-cost inputs, and compares the result with an operator-supplied maximum. It stores an append-only record linked to the token snapshot; a quote must be no more than 60 seconds old. A fresh passing record for the same snapshot is required for `BUY`. It never authorizes a paper/live trade. Fees already reflected in quote outputs must not be entered a second time.

Model version is stored with each evaluation. The backtest selects the latest evaluation for each snapshot and version. A signal is considered available only after its evaluation timestamp; the paper fill uses the first later market snapshot, then exits at the first same-pair snapshot between the configured horizon and `max_exit_delay_minutes` later (5 minutes by default). If a signal has no later fill snapshot or timely exit, it is counted as skipped. Report skipped signals alongside returns.

## Current limitations

RugCheck and Helius security/holder evidence are optional and capped. GeckoTerminal minute candles are also optional, capped, and stored separately. Buyer-wallet uniqueness remains unavailable. The manual execution-cost check depends on accurate, same-size, current Axiom quote values and a user-supplied cost limit. The 15-minute market snapshot freshness limit comes from `SNAPSHOT_MAX_AGE_SECONDS`; price-structure candle evidence has a stricter 5-minute freshness limit. Backtest fee and slippage inputs are assumptions, not verified Axiom fills. Calibrate them before interpreting strategy performance.
