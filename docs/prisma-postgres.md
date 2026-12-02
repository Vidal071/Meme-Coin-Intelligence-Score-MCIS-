# Prisma Postgres for MCIS research

Prisma Postgres is a managed PostgreSQL provider. The MCIS backend remains Python,
SQLAlchemy, psycopg, and Alembic; it does not require Prisma ORM.

## Connections

Generate a credential in the Prisma Console and keep both connection strings
outside Git. Convert the `postgres://` scheme to `postgresql+psycopg://` for
SQLAlchemy. Preserve the generated username, encoded password, database path,
and `?sslmode=require` query parameter.

```text
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@pooled.db.prisma.io:5432/postgres?sslmode=require
DIRECT_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@db.prisma.io:5432/postgres?sslmode=require
```

`DATABASE_URL` serves the API and collector. Alembic reads
`DIRECT_DATABASE_URL` when set; local PostgreSQL can omit it. Use a separate
database for tests. Do not point `TEST_DATABASE_URL` at the research database.
Run `alembic upgrade head` from `backend/` after verifying connectivity.

The connection and an always-on worker need to run on a host with access to
Prisma's PostgreSQL TCP endpoint. This workspace may not have that access.
An unclaimed database created by `npx create-db` expires after 72 hours; claim
it in a Prisma Free workspace before relying on it for retained observations.

## Capacity gate

The Free plan currently includes 200,000 operations and 2 GB storage per
workspace per month, and has no automatic backups. Operations stop at the
monthly limit. At a 300-second collection interval there can be about 8,640
runs per 30 days, leaving roughly 23 database operations per run even before
API/dashboard queries. Count actual database operations and storage growth over
24 hours before relying on the plan for continuous collection. A five-minute
polling interval cannot by itself establish a two-minute discovery target.

Keep independent exports of append-only observations and database backups.
The 7-day discovery coverage report remains UNKNOWN until the MCIS collector
and an independent reference feed both run continuously and can be matched by
Solana pair address and observation timestamp.
