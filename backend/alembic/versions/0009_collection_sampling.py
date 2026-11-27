"""Sampling frequency stored on each new collection run.

Revision ID: 0009_collection_sampling
Revises: 0008_primary_decision_columns
Create Date: 2026-11-04

Existing rows stay NULL. The application does not backfill them.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0009_collection_sampling"
down_revision: str | None = "0008_primary_decision_columns"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "collection_runs",
        sa.Column("collector_interval_seconds", sa.Numeric(), nullable=True),
    )
    op.add_column(
        "collection_runs",
        sa.Column("config_version", sa.Text(), nullable=True),
    )
    op.create_check_constraint(
        "ck_collection_runs_interval_positive",
        "collection_runs",
        "collector_interval_seconds IS NULL OR collector_interval_seconds > 0",
    )
    op.create_check_constraint(
        "ck_collection_runs_config_version_present",
        "collection_runs",
        "config_version IS NULL OR length(btrim(config_version)) > 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_collection_runs_config_version_present",
        "collection_runs",
        type_="check",
    )
    op.drop_constraint(
        "ck_collection_runs_interval_positive",
        "collection_runs",
        type_="check",
    )
    op.drop_column("collection_runs", "config_version")
    op.drop_column("collection_runs", "collector_interval_seconds")
