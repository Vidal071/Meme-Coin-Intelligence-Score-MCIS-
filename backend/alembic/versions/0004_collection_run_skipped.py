"""Allow a skipped collection run when a collector overlap is recorded.

Revision ID: 0004_collection_run_skipped
Revises: 0003_raw_payload_request
Create Date: 2026-11-02

"""

from alembic import op

revision: str = "0004_collection_run_skipped"
down_revision: str | None = "0003_raw_payload_request"
branch_labels: str | None = None
depends_on: str | None = None

_WITH_SKIPPED = "status IN ('started', 'success', 'partial_success', 'failed', 'skipped')"
_WITHOUT_SKIPPED = "status IN ('started', 'success', 'partial_success', 'failed')"


def upgrade() -> None:
    op.drop_constraint("ck_collection_runs_status", "collection_runs", type_="check")
    op.create_check_constraint(
        "ck_collection_runs_status",
        "collection_runs",
        _WITH_SKIPPED,
    )


def downgrade() -> None:
    op.drop_constraint("ck_collection_runs_status", "collection_runs", type_="check")
    op.create_check_constraint(
        "ck_collection_runs_status",
        "collection_runs",
        _WITHOUT_SKIPPED,
    )
