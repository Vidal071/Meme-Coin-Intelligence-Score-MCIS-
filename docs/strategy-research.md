# Strategy research protocol (Solana, 0.05 SOL)

Status: **untested on real MCIS observations**. The repository has no historical
export or connected research database in this environment. Passing unit tests
proves the evaluation logic, not profitability.

## Frozen hypothesis, version 1

Research a momentum continuation after two observations at most five minutes
apart. Three fixed variants require 1–3% price gain, 1.2–1.5× change in the
five-minute volume snapshot, at least 60–65% buys among at least 10 trades,
and $10k–$30k liquidity. Gains above 15% between observations are excluded.
The exact variants are frozen in `research/strategy_search.py`. Do not tune
them on the holdout. These are research candidates, not production BUY signals.

Only rows with `security_pass=true` and `execution_cost_pass=true` at the
**decision observation** can signal. Blank means unknown and prevents entry.
Populate those fields from evidence recorded before the decision, never from a
later evaluation. Keep rejected, delisted, and tokens with missing exits in the
dataset. Source collection must include an independent new-pair feed; latest
token profiles alone introduce promotion and survival selection bias.

## Input and reproducibility

CSV header:

```csv
token_address,pair_address,observed_at,price_usd,liquidity_usd,volume_5m_usd,buys_5m,sells_5m,security_pass,execution_cost_pass,decision_ready_at
```

Times must be ISO 8601 with a timezone. Use append-only, timestamped provider
observations and include observation availability time, not just candle open
time. Missing numeric fields are blank, not zero. Record source identifiers,
capture window, raw-data hash, and the evidence used for each safety/quote
flag with the export. Do not manually mark unknown flags `true` to obtain trades.
`decision_ready_at` is the latest availability time for the market snapshot,
security evaluation, and execution-cost check. It must fall within 60 seconds
of the market observation; the simulated fill must come afterward.

Revision `0014_snapshot_availability` records `available_at` on newly stored
snapshots. Old rows keep NULL and the exporter excludes them: a historical
`captured_at` value cannot prove when a quote was usable. The collector's
`available_at` is recorded at the database insert and represents the earliest
known availability; the simulation enters on a later stored observation.

To create the CSV from a collector database with migration `0014` applied,
run from `backend/` with `DATABASE_URL` in the environment:

```bash
PYTHONPATH=src python ../scripts/export_strategy_observations.py \
  --since 2026-12-01T00:00:00Z --until 2026-12-15T00:00:00Z \
  --output observations.csv
```

This command sets its transaction to read only. It exports only selected
primary Solana pairs. Security `true` requires a complete persisted MCIS v2
evaluation with `PASS` risk for that same snapshot; quote `true` requires a
passing manual cost check for that snapshot. Both must be recorded within 60
seconds of market availability and the quote must be for exactly 0.05 SOL.
Missing evidence remains blank. The manual
quote assumption must still be calibrated against observed Axiom fills.

From `backend/` with package and dependencies installed:

```bash
PYTHONPATH=src python ../scripts/strategy_search.py observations.csv \
  --sol-usd-price 200 --fee-bps 100 --slippage-bps 100
```

The earlier 70% of distinct timestamps selects one candidate only when there
are at least 30 closed training trades. The later 30% is a holdout and is not
used to choose thresholds. At least 30 closed holdout trades are required to
even label the result `research_only`; 30 is a minimum data gate, not proof of
an edge. The simulation enters on a subsequent snapshot within five minutes,
exits on a same-pair observation 15–20 minutes after entry, allows one open
position, and deducts fee/slippage on both sides. Results include missing
exits, a full-position-loss stress bound for those exits, loss of the top three
trades, and 50 bps extra fee **and** slippage on each side. The loss bound is
a scenario, not an observed fill. Intratrade drawdown, MEV, market impact,
priority/network fees, and changing SOL/USD are still unmodeled.
`gross_price_move_to_break_even_pct` is the gross price rise required to cover
the assumed percentage fee and slippage on both sides:
`(1 + fee)(1 + slippage) / ((1 - fee)(1 - slippage)) - 1`.
At 100 bps fee and 100 bps slippage per side this is about 4.08%; at 150 bps
each it is about 6.18%, before fixed network fees and adverse price impact.

## Decision gate

Do not promote a candidate based on training PnL or win rate. Require a frozen
holdout with adequate sample across multiple market conditions, positive net
outcome after calibrated Axiom execution costs, positive outcome after removing
the three best trades, tolerable missing-exit stress, and follow-up forward
paper trades with observed quotes. A positive holdout is still provisional.

Primary research on Solana meme-coin manipulation and the fragility of small
paper-trade samples motivates these checks:

- https://arxiv.org/abs/2507.01963
- https://arxiv.org/abs/2608.20271
- https://arxiv.org/abs/2606.08232

The published 190 paper trades belong to another system and do not establish
MCIS returns or permit reconstructing its entry filters from anonymized data.
