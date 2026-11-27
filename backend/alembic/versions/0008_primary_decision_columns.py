"""Queryable primary decision reason and liquidity status.

Revision ID: 0008_primary_decision_columns
Revises: 0007_token_primary_pairs
Create Date: 2026-11-04

"""

import sqlalchemy as sa
from alembic import op

revision: str = "0008_primary_decision_columns"
down_revision: str | None = "0007_token_primary_pairs"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "token_primary_pairs",
        sa.Column("decision_reason", sa.Text(), nullable=False),
    )
    op.add_column(
        "token_primary_pairs",
        sa.Column("liquidity_known", sa.Boolean(), nullable=False),
    )
    op.create_check_constraint(
        "ck_token_primary_pairs_decision_reason",
        "token_primary_pairs",
        "length(btrim(decision_reason)) > 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_token_primary_pairs_decision_reason",
        "token_primary_pairs",
        type_="check",
    )
    op.drop_column("token_primary_pairs", "liquidity_known")
    op.drop_column("token_primary_pairs", "decision_reason")
