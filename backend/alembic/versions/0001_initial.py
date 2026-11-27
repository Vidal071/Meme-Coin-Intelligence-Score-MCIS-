"""Empty initial revision. Tables arrive in a later migration.

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-02
"""

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
