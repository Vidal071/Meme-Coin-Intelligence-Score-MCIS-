"""Record availability for newly collected market snapshots.

Revision ID: 0014_snapshot_availability
Revises: 0013_execution_cost_checks
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_snapshot_availability"
down_revision: str | None = "0013_execution_cost_checks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Historical rows remain unknown; captured_at is not proof of availability.
    op.add_column("token_snapshots", sa.Column("available_at", sa.DateTime(timezone=True)))
    op.create_index("ix_token_snapshots_available_at", "token_snapshots", ["available_at"])


def downgrade() -> None:
    op.drop_index("ix_token_snapshots_available_at", table_name="token_snapshots")
    op.drop_column("token_snapshots", "available_at")
