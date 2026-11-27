# Meme Coin Intelligence

Research platform for Solana meme-coin market data. The allowed scope is analytics, alerts, research, and paper trading. Wallet signing, private keys, on-chain transactions, and auto-buy or auto-sell are out of scope.

The collector design in `docs/` is still a proposal. Revision `0002_research_schema` creates the research tables: tokens, pairs, collection runs, raw payloads, append-only token snapshots, windowed metrics, quality flags, and token outcomes.

## Layout

```text
backend/src/meme_coin_intelligence/
  api/  core/  collectors/  domain/  services/  repositories/
  quality/  analytics/  ai/  research/  paper_trading/  db/
backend/tests/
infra/docker-compose.yml
docs/
```

Python package path is `backend/src/meme_coin_intelligence`. Postgres is published on host port **5433**.

## Local run

Copy `.env.example` to `.env` and set `POSTGRES_PASSWORD`. Use the same password inside `DATABASE_URL` and `TEST_DATABASE_URL`.

From the repository root:

```text
docker compose --env-file .env -f infra/docker-compose.yml up -d
```

From `backend/`, with the virtualenv active and `.env` present at the repository root:

```text
alembic upgrade head
pytest
```

`alembic upgrade head` reads `DATABASE_URL` and migrates `meme_intel`. Run it again in a separate process whose `DATABASE_URL` is the `TEST_DATABASE_URL` value to stamp `meme_intel_test`. Do not leave that override in the shell. Pytest reads `TEST_DATABASE_URL` and refuses any other database name.

`GET /health` runs `SELECT 1`. A failed connection returns HTTP 503 with a fixed body and does not include the driver error.

The collector worker is a separate process from the API:

```text
python -m meme_coin_intelligence.worker
```

`docker compose --env-file .env -f infra/docker-compose.yml up -d` also starts that worker. Its first collection waits one `COLLECTOR_INTERVAL_SECONDS` interval. The default interval is 300 seconds. `GET /api/v1/operations/collector` requires the `X-Admin-Key` header to match `ADMIN_API_KEY`.

## Design notes

| Document | Contents |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | Environment audit and module decisions |
| [docs/database-schema.md](docs/database-schema.md) | Proposed tables, not yet migrated |
| [docs/api-integration.md](docs/api-integration.md) | DEX Screener design, not yet called |
| [docs/roadmap.md](docs/roadmap.md) | Phased delivery |
| [docs/testing-strategy.md](docs/testing-strategy.md) | Broader test plan |
| [docs/dependencies.md](docs/dependencies.md) | Earlier dependency notes |
