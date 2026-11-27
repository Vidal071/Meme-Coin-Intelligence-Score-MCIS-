"""Pair type, pair age, and token side.

Revision ID: 0005_pair_context
Revises: 0004_collection_run_skipped
Create Date: 2026-11-04

"""

import sqlalchemy as sa
from alembic import op

revision: str = "0005_pair_context"
down_revision: str | None = "0004_collection_run_skipped"
branch_labels: str | None = None
depends_on: str | None = None

_PAIR_TYPE = "pair_type IN ('bonding_curve', 'amm', 'unknown')"
_TOKEN_ROLE = "role IN ('base', 'quote', 'both')"


def upgrade() -> None:
    op.add_column(
        "pairs",
        sa.Column("pair_type", sa.Text(), nullable=True, server_default="unknown"),
    )
    op.execute(
        """
        UPDATE pairs
        SET pair_type = CASE lower(dex_id)
            WHEN 'pumpfun' THEN 'bonding_curve'
            WHEN 'meteoradbc' THEN 'bonding_curve'
            WHEN 'pumpswap' THEN 'amm'
            ELSE 'unknown'
        END
        """
    )
    op.alter_column("pairs", "pair_type", nullable=False, server_default="unknown")
    op.create_check_constraint("ck_pairs_pair_type", "pairs", _PAIR_TYPE)
    op.add_column(
        "token_snapshots",
        sa.Column("pair_created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "token_roles",
        sa.Column("token_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.CheckConstraint(_TOKEN_ROLE, name="ck_token_roles_role"),
        sa.ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("token_id"),
    )
    op.execute(
        """
        INSERT INTO token_roles (token_id, role)
        SELECT token_id,
               CASE
                   WHEN bool_or(side = 'base') AND bool_or(side = 'quote') THEN 'both'
                   WHEN bool_or(side = 'base') THEN 'base'
                   ELSE 'quote'
               END
        FROM (
            SELECT base_token_id AS token_id, 'base' AS side FROM pairs
            UNION ALL
            SELECT quote_token_id AS token_id, 'quote' AS side FROM pairs
        ) sides
        GROUP BY token_id
        """
    )


def downgrade() -> None:
    op.drop_table("token_roles")
    op.drop_column("token_snapshots", "pair_created_at")
    op.drop_constraint("ck_pairs_pair_type", "pairs", type_="check")
    op.drop_column("pairs", "pair_type")
