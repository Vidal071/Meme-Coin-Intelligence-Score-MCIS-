"""Append-only sampled reference pool pages.

Revision ID: 0015_discovery_reference
Revises: 0014_snapshot_availability
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015_discovery_reference"
down_revision: str | None = "0014_snapshot_availability"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "discovery_reference_polls",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("http_status", sa.Integer()),
        sa.Column("error", sa.Text()),
        sa.Column("payload", postgresql.JSONB()),
        sa.CheckConstraint("page BETWEEN 1 AND 10", name="ck_reference_page"),
        sa.CheckConstraint("status IN ('success', 'failed')", name="ck_reference_status"),
    )
    op.create_index("ix_reference_polls_observed", "discovery_reference_polls", ["observed_at"])
    op.create_table(
        "discovery_reference_pools",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "poll_id", sa.Uuid(),
            sa.ForeignKey("discovery_reference_polls.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("pair_address", sa.Text(), nullable=False),
        sa.Column("pool_created_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("poll_id", "pair_address", name="uq_reference_poll_pair"),
    )
    op.create_index("ix_reference_pools_pair", "discovery_reference_pools", ["pair_address"])
    for table in ("discovery_reference_polls", "discovery_reference_pools"):
        op.execute(f"""
            CREATE FUNCTION {table}_reject_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION '{table} is append-only'; END; $$;
        """)
        for event, granularity in (("UPDATE", "ROW"), ("DELETE", "ROW"), ("TRUNCATE", "STATEMENT")):
            op.execute(f"""
                CREATE TRIGGER {table}_reject_{event.lower()}
                BEFORE {event} ON {table} FOR EACH {granularity}
                EXECUTE FUNCTION {table}_reject_mutation()
            """)


def downgrade() -> None:
    for table in ("discovery_reference_pools", "discovery_reference_polls"):
        op.drop_table(table)
        op.execute(f"DROP FUNCTION {table}_reject_mutation()")
