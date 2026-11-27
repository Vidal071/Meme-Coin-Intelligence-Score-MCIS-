"""Document collection counter meanings.

Revision ID: 0006_collection_counter_meaning
Revises: 0005_pair_context
Create Date: 2026-11-04

"""

from alembic import op

revision: str = "0006_collection_counter_meaning"
down_revision: str | None = "0005_pair_context"
branch_labels: str | None = None
depends_on: str | None = None

_SUCCEEDED = (
    "Addresses whose pair response contained at least one pair. "
    "A pair already stored for the same collection still counts as succeeded."
)
_SKIPPED = (
    "Profiles that were not requested, plus requested addresses whose response "
    "contained no pair (no_pairs_returned)."
)
_FAILED = (
    "Technical failures only: timeout, parse error, HTTP error, persist error, "
    "or addresses left unprocessed by shutdown."
)


def upgrade() -> None:
    op.execute(f"COMMENT ON COLUMN collection_runs.succeeded IS '{_SUCCEEDED}'")
    op.execute(f"COMMENT ON COLUMN collection_runs.skipped IS '{_SKIPPED}'")
    op.execute(f"COMMENT ON COLUMN collection_runs.failed IS '{_FAILED}'")


def downgrade() -> None:
    op.execute("COMMENT ON COLUMN collection_runs.succeeded IS NULL")
    op.execute("COMMENT ON COLUMN collection_runs.skipped IS NULL")
    op.execute("COMMENT ON COLUMN collection_runs.failed IS NULL")
