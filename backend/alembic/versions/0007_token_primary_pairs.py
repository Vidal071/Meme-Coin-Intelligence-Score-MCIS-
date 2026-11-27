"""Append-only primary pair per token and collection.

Revision ID: 0007_token_primary_pairs
Revises: 0006_collection_counter_meaning
Create Date: 2026-11-04

"""

import sqlalchemy as sa
from alembic import op

revision: str = "0007_token_primary_pairs"
down_revision: str | None = "0006_collection_counter_meaning"
branch_labels: str | None = None
depends_on: str | None = None

_REJECT = """
CREATE FUNCTION token_primary_pairs_reject_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'token_primary_pairs is append-only';
END;
$$;
"""


def upgrade() -> None:
    op.create_table(
        "token_primary_pairs",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("token_id", sa.Uuid(), nullable=False),
        sa.Column("collection_id", sa.Uuid(), nullable=False),
        sa.Column("pair_id", sa.Uuid(), nullable=True),
        sa.Column("pair_address", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("rule", sa.Text(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["token_id"], ["tokens.id"], ondelete="RESTRICT", name="fk_token_primary_pairs_token"
        ),
        sa.ForeignKeyConstraint(
            ["collection_id"],
            ["collection_runs.collection_id"],
            ondelete="RESTRICT",
            name="fk_token_primary_pairs_collection",
        ),
        sa.ForeignKeyConstraint(
            ["pair_id"], ["pairs.id"], ondelete="RESTRICT", name="fk_token_primary_pairs_pair"
        ),
        sa.UniqueConstraint(
            "token_id", "collection_id", name="uq_token_primary_pairs_token_collection"
        ),
        sa.CheckConstraint(
            "status IN ('selected', 'unresolved')",
            name="ck_token_primary_pairs_status",
        ),
        sa.CheckConstraint("length(btrim(rule)) > 0", name="ck_token_primary_pairs_rule"),
    )
    op.execute(_REJECT)
    op.execute(
        """
        CREATE TRIGGER token_primary_pairs_reject_update
        BEFORE UPDATE ON token_primary_pairs
        FOR EACH ROW
        EXECUTE FUNCTION token_primary_pairs_reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER token_primary_pairs_reject_delete
        BEFORE DELETE ON token_primary_pairs
        FOR EACH ROW
        EXECUTE FUNCTION token_primary_pairs_reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER token_primary_pairs_reject_truncate
        BEFORE TRUNCATE ON token_primary_pairs
        FOR EACH STATEMENT
        EXECUTE FUNCTION token_primary_pairs_reject_mutation()
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS token_primary_pairs_reject_truncate ON token_primary_pairs"
    )
    op.execute("DROP TRIGGER IF EXISTS token_primary_pairs_reject_delete ON token_primary_pairs")
    op.execute("DROP TRIGGER IF EXISTS token_primary_pairs_reject_update ON token_primary_pairs")
    op.execute("DROP FUNCTION IF EXISTS token_primary_pairs_reject_mutation()")
    op.drop_table("token_primary_pairs")
