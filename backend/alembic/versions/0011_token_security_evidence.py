"""Store append-only links to provider token security evidence.

Revision ID: 0011_token_security_evidence
Revises: 0010_mcis_paper_trading
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011_token_security_evidence"
down_revision: str | None = "0010_mcis_paper_trading"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "token_security_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_id", sa.Uuid(), nullable=False),
        sa.Column("collection_id", sa.Uuid(), nullable=False),
        sa.Column("raw_payload_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("normalization_version", sa.Integer(), nullable=False),
        sa.Column("normalized_evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "length(btrim(provider)) > 0", name="ck_token_security_provider_present"
        ),
        sa.CheckConstraint(
            "normalization_version > 0", name="ck_token_security_normalization_positive"
        ),
        sa.ForeignKeyConstraint(["collection_id"], ["collection_runs.collection_id"],
                                ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["raw_payload_id"], ["raw_payloads.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_id", "provider", "collection_id",
                            name="uq_token_security_token_provider_collection"),
    )
    op.create_index("ix_token_security_token_captured", "token_security_snapshots",
                    ["token_id", "captured_at"])
    op.create_index(
        "ix_token_security_collection_id", "token_security_snapshots", ["collection_id"]
    )
    op.create_index(
        "ix_token_security_raw_payload_id", "token_security_snapshots", ["raw_payload_id"]
    )
    op.execute("""
        CREATE FUNCTION token_security_snapshots_reject_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'token_security_snapshots is append-only';
        END;
        $$;
    """)
    for event, granularity in (("UPDATE", "ROW"), ("DELETE", "ROW"), ("TRUNCATE", "STATEMENT")):
        op.execute(f"""
            CREATE TRIGGER token_security_snapshots_reject_{event.lower()}
            BEFORE {event} ON token_security_snapshots
            FOR EACH {granularity}
            EXECUTE FUNCTION token_security_snapshots_reject_mutation()
        """)


def downgrade() -> None:
    for event in ("truncate", "delete", "update"):
        op.execute(f"DROP TRIGGER IF EXISTS token_security_snapshots_reject_{event} "
                   "ON token_security_snapshots")
    op.execute("DROP FUNCTION IF EXISTS token_security_snapshots_reject_mutation()")
    op.drop_index("ix_token_security_raw_payload_id", table_name="token_security_snapshots")
    op.drop_index("ix_token_security_collection_id", table_name="token_security_snapshots")
    op.drop_index("ix_token_security_token_captured", table_name="token_security_snapshots")
    op.drop_table("token_security_snapshots")
