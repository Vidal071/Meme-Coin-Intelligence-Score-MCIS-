# Historical database schema proposal

This document preserves the original schema proposal and uses some legacy names. It is not the live database contract. The implemented schema is managed by Alembic revisions through `0010_mcis_paper_trading`; see [data-dictionary.md](data-dictionary.md) and the migration files for current names and constraints.

PostgreSQL 16. Schema `public`. This document is the contract for the first Alembic revision. It is not a migration yet.

Principles:

- Identity tables may update "last seen" and the latest non-null name or symbol.
- `market_snapshots` and `collection_logs` only receive inserts. Snapshot columns are not updated after insert.
- Missing API fields become NULL. They are not stored as zero.
- Timestamps are `timestamptz`, written in UTC.
- Primary keys for tokens, pairs, and logs are UUIDs generated in the application, so tests do not depend on a database extension.
- Snapshot primary keys are `bigint generated always as identity` because that table is append-only and high volume.

## Entity relationship

```text
collection_logs 1 ---< market_snapshots >--- 1 trading_pairs >--- 1 tokens
```

A snapshot always points at the pair, the token, and the collection run that wrote it.

## tokens

One row per chain address.

| Column | Type | Null | Notes |
| --- | --- | --- | --- |
| id | uuid | no | Primary key |
| chain_id | text | no | Phase 1 value `solana` |
| address | text | no | Exact address |
| name | text | yes | Latest non-null observed name |
| symbol | text | yes | Latest non-null observed symbol |
| profile_url | text | yes | Latest non-null profile URL |
| first_seen_at | timestamptz | no | First successful identity insert |
| last_seen_at | timestamptz | no | Last run that observed the address |
| created_at | timestamptz | no | Row insert time |
| updated_at | timestamptz | no | Last identity update |

Constraints and indexes:

- Primary key `(id)`
- Unique `(chain_id, address)`
- Check `char_length(address) between 32 and 44`
- Check `chain_id = lower(chain_id)`
- Index `(last_seen_at)`

Update rule: on conflict on `(chain_id, address)`, set `last_seen_at`. Set `name`, `symbol`, or `profile_url` only when the new value is non-null. Never replace a non-null name or symbol with null.

## trading_pairs

One row per on-chain pair address. The researched meme token is `token_id`. The other side is stored as quote metadata even when the meme token is the quote asset in the API object.

| Column | Type | Null | Notes |
| --- | --- | --- | --- |
| id | uuid | no | Primary key |
| token_id | uuid | no | Foreign key to `tokens.id` |
| chain_id | text | no | |
| pair_address | text | no | Exact pair address |
| dex_id | text | no | API `dexId` |
| token_side | text | no | `base` or `quote` |
| quote_token_address | text | yes | The other token |
| quote_token_symbol | text | yes | |
| pair_created_at | timestamptz | yes | Parsed from `pairCreatedAt` when valid |
| is_primary | boolean | no | Default false. Current selection only |
| primary_reason | text | yes | Stable code, for example `highest_base_liquidity` |
| first_seen_at | timestamptz | no | |
| last_seen_at | timestamptz | no | |
| created_at | timestamptz | no | |
| updated_at | timestamptz | no | |

Constraints and indexes:

- Primary key `(id)`
- Foreign key `token_id` references `tokens(id)`
- Unique `(chain_id, pair_address)`
- Check `token_side in ('base', 'quote')`
- Check `char_length(pair_address) between 32 and 44`
- Index `(token_id)`
- Unique partial index on `(token_id)` where `is_primary`

`is_primary` is the current pointer. Changing it does not move or delete snapshots. The reason and the liquidity used for that choice are copied into `collection_logs.details` for that run, so a past selection can be reconstructed without editing snapshots.

If two runs disagree about `dex_id` or `token_side` for the same pair address, the new non-null values update the identity row and the previous snapshot bodies still hold the old raw JSON. A change of `token_id` for an existing pair address is rejected and logged. A pair address is not silently reassigned to another token.

## market_snapshots

One row per pair per collection run.

| Column | Type | Null | Notes |
| --- | --- | --- | --- |
| id | bigint identity | no | Primary key |
| collection_log_id | uuid | no | Foreign key |
| token_id | uuid | no | Foreign key |
| trading_pair_id | uuid | no | Foreign key |
| collected_at | timestamptz | no | Response receipt time, UTC |
| source | text | no | `dexscreener` |
| validation_rule_version | smallint | no | `1` |
| token_name | text | yes | Observed on this run |
| token_symbol | text | yes | Observed on this run |
| price_usd | numeric | yes | |
| market_cap_usd | numeric | yes | |
| fdv_usd | numeric | yes | |
| liquidity_usd | numeric | yes | |
| volume_m5_usd | numeric | yes | |
| volume_h1_usd | numeric | yes | |
| volume_h6_usd | numeric | yes | |
| volume_h24_usd | numeric | yes | |
| price_change_m5_pct | numeric | yes | Negative means a decline and is valid |
| price_change_h1_pct | numeric | yes | |
| price_change_h6_pct | numeric | yes | |
| price_change_h24_pct | numeric | yes | |
| buys_m5 | integer | yes | |
| sells_m5 | integer | yes | |
| buys_h1 | integer | yes | |
| sells_h1 | integer | yes | |
| buys_h6 | integer | yes | |
| sells_h6 | integer | yes | |
| buys_h24 | integer | yes | |
| sells_h24 | integer | yes | |
| pair_created_at | timestamptz | yes | Observation of the API value |
| price_valid | boolean | no | |
| liquidity_valid | boolean | no | |
| validation_flags | text[] | no | Empty array when clean |
| raw_payload | jsonb | no | Pair object |

`numeric` is unbounded on purpose. Meme prices can be far below `10^-18`, and a fixed scale would round them. Application code uses `Decimal`.

Constraints and indexes:

- Primary key `(id)`
- Foreign keys to `collection_logs`, `tokens`, and `trading_pairs`
- Unique `(collection_log_id, trading_pair_id)` so a retried run cannot double-insert
- Check `source = 'dexscreener'` for Phase 1
- Check `validation_rule_version >= 1`
- Index `(token_id, collected_at desc)`
- Index `(trading_pair_id, collected_at desc)`
- Index `(collected_at desc)`

There is no unique constraint on price or on `collected_at` alone. Two runs that receive the same cached body still store two observations, because the receipt times differ. That is history, not a duplicate.

The same pair may appear twice in one payload. The repository keeps the first occurrence and counts the rest as duplicates for that run.

## collection_logs

| Column | Type | Null | Notes |
| --- | --- | --- | --- |
| id | uuid | no | Primary key. Also the idempotency scope |
| job_name | text | no | `collect_markets` |
| status | text | no | `running`, `succeeded`, `partial`, `failed` |
| started_at | timestamptz | no | |
| finished_at | timestamptz | yes | |
| profiles_seen | integer | no | Default 0 |
| profiles_solana | integer | no | Default 0 |
| profiles_invalid | integer | no | Default 0 |
| pairs_seen | integer | no | Default 0 |
| pairs_invalid | integer | no | Default 0 |
| snapshots_inserted | integer | no | Default 0 |
| snapshots_skipped | integer | no | Default 0 |
| http_429_count | integer | no | Default 0 |
| error_count | integer | no | Default 0 |
| error_message | text | yes | Last terminal error, truncated |
| details | jsonb | no | Batch stats, selection decisions, header ages |

Constraints and indexes:

- Primary key `(id)`
- Check `status in ('running', 'succeeded', 'partial', 'failed')`
- Check counters `>= 0`
- Index `(started_at desc)`
- Index `(status)`

Status meanings:

| Status | When |
| --- | --- |
| running | Row created at start |
| succeeded | Transport finished and every accepted pair was inserted or intentionally skipped |
| partial | At least one snapshot was inserted, and at least one batch or pair failed |
| failed | No snapshot insert, and the run ended in error |

## Integrity behavior

| Situation | Behavior |
| --- | --- |
| Same token in a later run | Update `last_seen_at`. Keep the row. |
| Same pair in a later run | Update `last_seen_at` and possibly `is_primary`. Insert a new snapshot. |
| Retry of the same `collection_log_id` | Unique constraint skips the snapshot. `snapshots_skipped` increments. |
| Missing price or liquidity | NULL column, flag, row still inserted when the pair has an address and a dex id |
| Negative price or liquidity | Stored number, `*_valid = false`, flag. The number is not replaced |
| Zero price or zero liquidity | Stored zero, `*_valid = false`, flag. Zero was observed |
| Unparseable numeric string | NULL column, flag, raw JSON preserved |
| Pair payload that is not an object | No snapshot. `pairs_invalid` increments |

Research queries that need tradable prints filter `price_valid` and `liquidity_valid`. The base table keeps the rejected observations so the filter is auditable.

## Pair creation time parsing

`pairCreatedAt` is an integer. The raw value always remains inside `raw_payload`.

| Raw integer | Interpretation |
| --- | --- |
| `100_000_000_000` through `99_999_999_999_999` | Unix milliseconds |
| `1_000_000_000` through `99_999_999_999` | Unix seconds |
| Anything else, or a non-integer | `pair_created_at` NULL, flag `pair_created_at_invalid` |

## Deferred physical design

Monthly partitioning of `market_snapshots` waits until row volume shows it is needed. Phase 1 uses a single heap and the indexes above. A retention job is out of scope; nothing in Phase 1 deletes snapshots.

## Current additive MCIS tables

Revision `0010_mcis_paper_trading` adds:

- `mcis_evaluations`: append-only decision and score output tied to a token snapshot and score version. Missing evidence is retained in component, reason, and warning JSON.
- `paper_trades`: paper-only open/closed position values. Position size is constrained to at most 0.05 SOL.
- `paper_trade_events`: `OPENED` and `CLOSED` audit events with the simulated fill assumptions and result.

The live schema uses `token_snapshots` and `snapshot_metrics` for market history. No live-order, wallet-key, or signing tables exist.
