# Development roadmap

Phase 1 starts only after the proposal in this folder is approved. Each step has an exit check. A later phase does not begin because the previous one compiled; it begins after its data has been reviewed.

## Phase 0. This document set

Delivered now.

Exit: reviewer accepts the README checklist, or sends amendments. No collector is written in this phase.

## Phase 1. Foundation and market collection

Ordered so a failure is local.

1. Repository metadata: `pyproject.toml`, `.gitignore`, `.env.example`, `README` run instructions. Initialize git when asked.
2. Package skeleton under `src/meme_coin_intelligence/` with the modules in [architecture.md](architecture.md). Empty modules stay free of business logic.
3. Settings and JSON logging. A unit test proves a database URL password does not appear in a formatted log line.
4. Docker Compose for Postgres 16 on host port 5433, plus the first Alembic revision matching [database-schema.md](database-schema.md).
5. DEX Screener client: timeout, verify, rate bucket, retry. Unit tests use mocked transport only.
6. Profile filter, pair parser, pair selector, validation rule version 1.
7. Repositories and the collection job. Integration tests run against the project database.
8. One manual collection pass, then a recorded note of row counts and a sample of NULL versus zero handling. That note is the reproducibility check.
9. Read-only FastAPI health route: process up, and database `select 1`. No market-routing beyond a latest-run status if the job is already done.

Exit:

- Unit tests pass without network and without Postgres.
- Integration tests pass against the Docker database on port 5433.
- A rerun with the same collection id does not add snapshot rows.
- A fixture missing `marketCap` stores NULL, and a fixture with `0` stores `0` plus `market_cap_zero`.
- No order, wallet, signal, or sentiment module exists.

## Phase 2. Research-quality collection

Separate approval. Candidates, not commitments:

- Shared rate limiter if more than one process will call DEX Screener.
- A second discovery source aimed at new pools, so research is not limited to promoted profiles.
- Freshness views and a data-quality report in Pandas.
- Abandoned `running` logs older than a threshold, marked `failed` without deleting snapshots.
- Partitioning review once snapshot volume is measured.

## Phase 3 and after

These stay out of implementation until a design for each one is accepted.

| Later capability | Data it will need first |
| --- | --- |
| Social sentiment | A defined text source and a stored raw post, plus the Grok request and response |
| Token risk | On-chain holders, authorities, and liquidity locks from a named source |
| Strategy research | A frozen snapshot sample and an explicit hypothesis |
| Signals | A strategy that survived a backtest with costs |
| Backtesting | Point-in-time snapshots already stored by Phase 1, with no look-ahead join |
| Paper trading | A signal contract and a fill simulator. Still no live orders |

## Operating defaults proposed for Phase 1

| Knob | Default | Why |
| --- | --- | --- |
| Profile poll | 60 seconds | Matches the profile cache and stays under 60/minute |
| Address batch size | 30 | API maximum |
| Profile budget | 50/minute | Headroom under the documented 60 |
| Pair budget | 240/minute | Headroom under the documented 300 |
| Snapshot max age for "fresh" queries | 900 seconds | A research screen, not a delete rule |
| Collector processes | 1 | The in-process limiter is not shared |

## Explicitly deferred from the first code change

Trading execution, wallet keys, Grok prompts, signal tables, backtest engines, and live API tests in the unit suite.
