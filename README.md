# Meme Coin Intelligence

Research platform for Solana meme-coin market data. The allowed scope is analytics, alerts, research, and paper trading. Wallet signing, private keys, on-chain transactions, and auto-buy or auto-sell are out of scope.

The Solana DEX Screener collector, primary-pair selection, data-quality checks, and append-only market history are implemented. Database revisions run through `0010_mcis_paper_trading`, which adds versioned MCIS evaluations and paper-trade records.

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

To run the API locally from `backend/` with the virtual environment active:

```text
uvicorn meme_coin_intelligence.api.app:app --host 127.0.0.1 --port 8000
```

The collector worker is a separate process from the API:

```text
python -m meme_coin_intelligence.worker
```

`docker compose --env-file .env -f infra/docker-compose.yml up -d` also starts that worker. Its first collection waits one `COLLECTOR_INTERVAL_SECONDS` interval. The default interval is 300 seconds. `GET /api/v1/operations/collector` requires the `X-Admin-Key` header to match `ADMIN_API_KEY`.

## MCIS scoring and paper research

`GET /api/v1/mcis/rankings` returns the latest Solana score, rank, and research signal. `POST /api/v1/mcis/evaluate` stores versioned evaluations and requires `X-Admin-Key`. Paper-trading endpoints also require that key and only accept a persisted complete `BUY`; they never submit live orders. Backtests require explicit fee, slippage, horizon, and SOL/USD assumptions. See [docs/mcis-scoring.md](docs/mcis-scoring.md), [docs/paper-trading.md](docs/paper-trading.md), and [docs/axiom-manual-handoff.md](docs/axiom-manual-handoff.md).

The read-only strategy research export and frozen walk-forward experiments are documented in [docs/strategy-research.md](docs/strategy-research.md). They require real timestamped observations and do not change production BUY eligibility.

## Design notes

| Document | Contents |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | Historical environment audit and module decisions |
| [docs/database-schema.md](docs/database-schema.md) | Research tables, constraints, and migration lineage |
| [docs/api-integration.md](docs/api-integration.md) | DEX Screener source mapping and collector behavior |
| [docs/roadmap.md](docs/roadmap.md) | Delivered capabilities and remaining data gaps |
| [docs/testing-strategy.md](docs/testing-strategy.md) | Broader test plan |
| [docs/dependencies.md](docs/dependencies.md) | Earlier dependency notes |
| [docs/discovery-latency.md](docs/discovery-latency.md) | Read-only measurement of first observed Solana pairs and its coverage limits |
