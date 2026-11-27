# Dependencies

Nothing in this list is installed yet. Versions below are lower bounds chosen from releases that exist as of 2026-11-01 and that declare Python 3.12+ support, including 3.14 where the projects have said so. The lockfile is created during implementation on this machine's Python 3.14.6, then committed. If a wheel is missing for 3.14, the fallback interpreter already installed is 3.13.14. Python 3.12 is not installed here.

## Runtime

| Requirement | Role |
| --- | --- |
| Python `>=3.12` | Language. Local development on 3.14.6 |
| PostgreSQL 16 | Database. Docker image `postgres:16`, host port 5433 |
| Docker | Runs that database. Docker 29.7.2 is installed |

PostgreSQL is not installed as a host service. The app will not look for a system `psql`.

## Python packages

Direct dependencies to declare in `pyproject.toml`:

| Package | Bound | Phase 1 use |
| --- | --- | --- |
| fastapi | `>=0.115` | Health and latest-run read API |
| uvicorn | `>=0.32` | ASGI server |
| sqlalchemy | `>=2.0.55,<2.2` | ORM and Core inserts. 2.0 API |
| alembic | `>=1.16` | Schema revisions. 1.20 line supports 3.14 |
| pydantic | `>=2.10` | Payload and settings models |
| pydantic-settings | `>=2.6` | Environment configuration |
| httpx | `>=0.27` | DEX Screener client |
| psycopg[binary] | `>=3.2` | PostgreSQL driver |
| pandas | `>=2.2` | Later QC exports. Not used to parse API JSON |
| pytest | `>=8.3` | Test runner |
| respx | `>=0.21` | HTTPX mocks for unit tests |

Development-only: `pytest` and `respx`.

Not introduced in Phase 1: an HTTP retry library, an async driver, a Redis limiter, ORMs besides SQLAlchemy, or an exchange trading SDK.

Pandas is part of the requested stack. The collector parses with `Decimal` so a DataFrame cannot change a price on the way in.

## Environment variables

`.env.example` will ship in the implementation step. The real `.env` is gitignored.

| Variable | Required | Proposed default |
| --- | --- | --- |
| `DATABASE_URL` | yes | unset. Example host `127.0.0.1:5433`, database `meme_intel` |
| `TEST_DATABASE_URL` | for integration tests | unset. Database `meme_intel_test` on the same server |
| `DEXSCREENER_BASE_URL` | no | `https://api.dexscreener.com` |
| `HTTP_CONNECT_TIMEOUT_SECONDS` | no | `5` |
| `HTTP_READ_TIMEOUT_SECONDS` | no | `20` |
| `HTTP_MAX_ATTEMPTS` | no | `4` |
| `PROFILE_REQUESTS_PER_MINUTE` | no | `50` |
| `PAIR_REQUESTS_PER_MINUTE` | no | `240` |
| `TOKEN_BATCH_SIZE` | no | `30` |
| `MARKET_SNAPSHOT_MAX_AGE_SECONDS` | no | `900` |
| `LOG_LEVEL` | no | `INFO` |

`DATABASE_URL` uses `postgresql+psycopg://`. The password is only in the environment or a local `.env`. Settings logging redacts the userinfo of that URL. There is no `HTTP_VERIFY_SSL` switch.

Postgres container variables, also local-only:

| Variable | Purpose |
| --- | --- |
| `POSTGRES_DB` | `meme_intel` |
| `POSTGRES_USER` | application role |
| `POSTGRES_PASSWORD` | role password |

The test database is created by an explicit `CREATE DATABASE meme_intel_test` against this server during implementation, owned by the same role. It is not the database listening on port 5432.

## Process tools

| Tool | Use |
| --- | --- |
| `pytest` | Unit gate, then integration gate |
| `alembic` | `upgrade head` for local and test databases |
| `ruff` | Optional at implementation time if the reviewer wants a formatter and linter. Not required by the stack list |

No cloud account, Grok key, or exchange key is required for Phase 1.
