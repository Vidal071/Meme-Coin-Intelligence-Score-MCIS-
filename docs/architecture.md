# Architecture

Status: historical design proposal and environment audit (2026-11-01). The current implementation and remaining gaps are tracked in [roadmap.md](roadmap.md).

Phase 1 builds a collector and a historical market store. Later phases can add sentiment, risk, signals, backtests, and paper trading only after their own design review. Those capabilities are absent from this proposal's implementation scope.

## 1. Environment audit

Checked on this machine before any files were added. The workspace had zero files.

| Check | Result | Consequence |
| --- | --- | --- |
| Workspace | `C:\project\meme-coint-intelligence`, empty, created 2026-11-01 | Write the proposal here |
| Requested path `C:\project\meme-coin-intelligence` | Does not exist | Do not create a second tree |
| Git | 2.56.0 installed. This directory is not a repository | Initialize git only after approval |
| Python | 3.14.6 at `C:\Python314\python.exe` (default). 3.13.14 also installed. 3.12 is not installed | Target `>=3.12`, develop on 3.14.6 |
| OpenSSL | 3.5.7 via the 3.14 build | TLS verification stays on |
| PostgreSQL client or Windows service | Not installed | Do not connect to a guessed local instance |
| Docker | 29.7.2 | Use a project-owned Postgres 16 container |
| Host port 5432 | Listening. Owned by container `school_reports_db` (`postgres:16-alpine`) | This project uses host port **5433**. It never uses that other database |

No existing project files were present, so nothing was overwritten.

## 2. Goals that constrain the design

- Every stored market number must come from a parsed API field or remain NULL.
- A later collection run appends a snapshot. It does not update a previous snapshot.
- Parsing, validation, persistence, and HTTP transport are separate modules with separate tests.
- Secrets and the database URL come from the environment.
- Logs omit credentials and do not print a full response body at INFO.

## 3. Decisions

### ADR-001. Single import package

Requested layout lists `src/api`, `src/core`, and the other top-level modules. Those names collide with common libraries if they sit directly on `PYTHONPATH`.

Proposed tree:

```text
src/meme_coin_intelligence/
  api/              HTTP adapters. No collection or SQL here.
  core/             Settings, clocks, logging, shared enums.
  db/               Engine, session factory, Alembic entry.
  models/           SQLAlchemy table models.
  schemas/          Pydantic models for API payloads and validated rows.
  services/         Use cases: discover, select pair, persist, freshness.
  collectors/       DEX Screener HTTP client, rate limit, retry.
  repositories/     Inserts and queries. The only SQL writers.
  jobs/             CLI entry that runs one collection pass.
  utils/            Decimal, time, and address helpers with no I/O.
tests/
  unit/
  integration/
  fixtures/         Checked-in JSON responses used by unit tests.
docs/
```

`pytest` and the application both use `src` as the package root. Imports look like `meme_coin_intelligence.collectors`.

### ADR-002. Sync collector, sync database session

The first workload is a batch job: fetch, validate, insert. A synchronous HTTPX client and a synchronous SQLAlchemy 2 session keep the transaction boundary obvious. FastAPI, when added, calls the same services for read-only status. Async is deferred until a concurrent API workload exists.

### ADR-003. Dedicated Postgres, host port 5433

PostgreSQL is not installed on the host. Docker will run `postgres:16` with:

- container port 5432
- host port 5433
- database `meme_intel`
- user and password from the environment
- data volume owned by this project

The container already bound to host 5432 belongs to another application. This project will not create roles, databases, or extensions there.

Application timestamps are timezone-aware UTC. The session sets `timezone=UTC`.

### ADR-004. Discovery source is promoted profiles

`GET /token-profiles/latest/v1` returns the latest enhanced token profiles (the public "latest profiles" feed). Official fields are profile metadata: `url`, `chainId`, `tokenAddress`, `icon`, `header`, `description`, `links`. That response has no price, liquidity, or volume.

Phase 1 still uses this feed, because that is the requested discovery source. Research notes must state the bias: a token appears here after a profile is published, which is not the same event as minting or first liquidity.

A later discovery source (new pairs, chain logs) needs its own design. It is not part of Phase 1.

### ADR-005. Batch pair lookup

After Solana filtering, market data comes from:

`GET /tokens/v1/solana/{address1,address2,...}`

The reference allows up to 30 addresses per request and documents this family at 300 requests per minute. One batch costs one request. Per-token `/token-pairs/v1/...` remains a fallback if a batch response cannot be attributed, and it is not the steady-state path.

### ADR-006. Append-only observations

`market_snapshots` is insert-only. Corrections are new rows plus a validation flag, or a later reviewed migration. `tokens.name` and `tokens.symbol` hold the latest non-null observation. A null field in a new payload does not erase a name already stored. The name and symbol seen on each run are also copied onto that snapshot, so history survives a later rename.

### ADR-007. Raw payload retained

Each snapshot stores the pair object as `jsonb`. Re-parsing after a rule change does not require another API call. Logs do not duplicate that body at INFO; the database is the archive.

### ADR-008. Validation rules are versioned

Each snapshot records `validation_rule_version`. Phase 1 writes version `1`. Changing a rule later does not rewrite old flags.

### ADR-009. Pandas stays out of the parse path

JSON numbers are decoded with `decimal.Decimal`. Pandas is available for later research tables and exports. The collector does not round through `float` or through a DataFrame.

### ADR-010. No trading path in the module map

There is no orders module, wallet module, or signer. Jobs only read the public market API and write the research database.

## 4. Runtime shape

```text
job
  -> DiscoveryService
       -> DexScreenerClient.get_latest_profiles()
       -> filter Solana profiles
       -> DexScreenerClient.get_token_batches()
       -> PairSelector
       -> SnapshotValidator
       -> MarketRepository.append()
       -> CollectionLogRepository.finish()
```

Dependency direction:

```text
jobs -> services -> collectors
                 -> repositories -> models -> db
                 -> schemas
api  -> services
core and utils are imported by the layers above
collectors do not import repositories
repositories do not import collectors
api does not import collectors or repositories
```

One collection pass owns one database transaction for its successful inserts, and always writes a `collection_logs` row. If the process dies mid-run, the log stays `running` until an operator marks it or a later sweep marks abandoned runs. The sweep is a documented follow-up, not a silent delete of snapshots.

## 5. Module responsibilities

| Module | Responsibility |
| --- | --- |
| `core.config` | `pydantic-settings` model. Required database URL. Default API base URL. Timeouts, retry counts, rate budgets, freshness window. |
| `core.logging` | JSON logs to stdout. Redacts URLs that contain a password. |
| `collectors.dexscreener` | HTTP, timeout, retry, local rate limit, status handling. Returns parsed JSON or a typed transport error. |
| `schemas.dexscreener` | Tolerant Pydantic models. Unknown keys ignored. Missing keys stay absent. |
| `services.discovery` | Orchestrates one pass. Counts skips. Never fills in a price. |
| `services.pairs` | Pure pair selection. |
| `services.validation` | Pure price, liquidity, volume, and transaction checks. |
| `services.freshness` | Compares `collected_at` with the configured max age. |
| `repositories.*` | Upsert identity rows. Insert snapshots. Insert logs. |
| `api` | Health and latest-run status, added after the collector is tested. |
| `jobs.collect_markets` | `python -m meme_coin_intelligence.jobs.collect_markets` |

## 6. Identity rules

- Solana token and pair addresses are stored exactly as received. They are case-sensitive. They are not lowercased.
- `chain_id` is stored lowercased. A profile matches Solana when `chainId` strips and lowercases to `solana`.
- A profile without `chainId` or `tokenAddress` is skipped and counted.
- A token address must be 32 to 44 characters from the Bitcoin/Solana base58 alphabet. Strings with a `0x` prefix are rejected.
- The same address in one profile response is fetched once.

## 7. Freshness

Freshness is a read of stored time, not a synthesized market value.

- `collected_at` is the UTC time when the HTTP response for that batch was received. Every pair in that response shares that timestamp.
- `pair_created_at` is the API's pair creation time, converted from the raw integer. It is never copied into `collected_at`.
- A snapshot is fresh when `now - collected_at <= MARKET_SNAPSHOT_MAX_AGE_SECONDS` (proposed default 900).
- Stale snapshots stay in the table. Queries that want a fresh book filter on `collected_at`.
- A `collected_at` more than five minutes in the future is stored and flagged `clock_skew`.

## 8. Logging

| Level | Examples |
| --- | --- |
| INFO | Run id, duration, profile count, Solana count, batch count, insert count, skip count |
| WARNING | Invalid profile, invalid pair, 429, retry, validation flag |
| ERROR | Retries exhausted, database failure |

Each line includes `collection_id` when a run exists. Response bodies are DEBUG only, and DEBUG is off by default.

## 9. Configuration surface

See [dependencies.md](dependencies.md) for the variable list. Defaults live in code. Secrets do not. `SSL` verification is the HTTPX default `verify=True`, set explicitly in the client constructor. There is no setting to turn it off.

## 10. Approval checklist

The open choices are listed in the repository `README.md`. Coding starts after those are accepted or amended.
