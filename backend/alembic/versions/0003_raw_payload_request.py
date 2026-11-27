"""Idempotency key for stored DEX responses.

Revision ID: 0003_raw_payload_request
Revises: 0002_research_schema
Create Date: 2026-11-02

"""

from alembic import op

revision: str = "0003_raw_payload_request"
down_revision: str | None = "0002_research_schema"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_raw_payloads_collection_endpoint_params",
        "raw_payloads",
        ["collection_id", "endpoint", "request_params"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_raw_payloads_collection_endpoint_params",
        "raw_payloads",
        type_="unique",
    )
