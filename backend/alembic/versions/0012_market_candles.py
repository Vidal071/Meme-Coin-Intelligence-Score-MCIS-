"""Store append-only provider minute OHLCV observations.

Revision ID: 0012_market_candles
Revises: 0011_token_security_evidence
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_market_candles"
down_revision: str | None = "0011_token_security_evidence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "market_candles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_id", sa.Uuid(), nullable=False),
        sa.Column("pair_id", sa.Uuid(), nullable=False),
        sa.Column("collection_id", sa.Uuid(), nullable=False),
        sa.Column("raw_payload_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("interval", sa.Text(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("open", sa.Numeric(), nullable=True),
        sa.Column("high", sa.Numeric(), nullable=True),
        sa.Column("low", sa.Numeric(), nullable=True),
        sa.Column("close", sa.Numeric(), nullable=True),
        sa.Column("volume", sa.Numeric(), nullable=True),
        sa.Column("quality_flags", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("normalization_version", sa.Integer(), nullable=False),
        sa.CheckConstraint("interval = '1m'", name="ck_market_candles_interval"),
        sa.CheckConstraint(
            "normalization_version > 0", name="ck_market_candles_version_positive"
        ),
        sa.ForeignKeyConstraint(["collection_id"], ["collection_runs.collection_id"],
                                ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["pair_id"], ["pairs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["raw_payload_id"], ["raw_payloads.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "collection_id", "pair_id", "interval", "opened_at",
            name="uq_market_candles_collection_pair_open",
        ),
    )
    op.create_index(
        "ix_market_candles_pair_open", "market_candles", ["pair_id", "opened_at"]
    )
    op.create_index(
        "ix_market_candles_token_open", "market_candles", ["token_id", "opened_at"]
    )
    op.create_index("ix_market_candles_raw_payload_id", "market_candles", ["raw_payload_id"])
    op.execute("""
        CREATE FUNCTION market_candles_reject_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'market_candles is append-only';
        END;
        $$;
    """)
    for event, granularity in (("UPDATE", "ROW"), ("DELETE", "ROW"), ("TRUNCATE", "STATEMENT")):
        op.execute(f"""
            CREATE TRIGGER market_candles_reject_{event.lower()}
            BEFORE {event} ON market_candles
            FOR EACH {granularity}
            EXECUTE FUNCTION market_candles_reject_mutation()
        """)


def downgrade() -> None:
    for event in ("truncate", "delete", "update"):
        op.execute(
            f"DROP TRIGGER IF EXISTS market_candles_reject_{event} ON market_candles"
        )
    op.execute("DROP FUNCTION IF EXISTS market_candles_reject_mutation()")
    op.drop_index("ix_market_candles_raw_payload_id", table_name="market_candles")
    op.drop_index("ix_market_candles_token_open", table_name="market_candles")
    op.drop_index("ix_market_candles_pair_open", table_name="market_candles")
    op.drop_table("market_candles")
