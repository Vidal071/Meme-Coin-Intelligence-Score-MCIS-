"""Research tables for tokens, payloads, and append-only snapshots.

Revision ID: 0002_research_schema
Revises: 0001_initial
Create Date: 2026-11-02

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_research_schema"
down_revision: str | None = "0001_initial"
branch_labels: str | None = None
depends_on: str | None = None

_APPEND_ONLY_FUNCTION = """
CREATE FUNCTION token_snapshots_reject_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'token_snapshots is append-only';
END;
$$;
"""


def upgrade() -> None:
    op.create_table(
        "tokens",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("chain", sa.Text(), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.UniqueConstraint("chain", "address", name="uq_tokens_chain_address"),
        sa.CheckConstraint("length(btrim(chain)) > 0", name="ck_tokens_chain_present"),
        sa.CheckConstraint("length(btrim(address)) > 0", name="ck_tokens_address_present"),
    )
    op.create_table(
        "pairs",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("chain", sa.Text(), nullable=False),
        sa.Column("pair_address", sa.Text(), nullable=False),
        sa.Column("base_token_id", sa.Uuid(), nullable=False),
        sa.Column("quote_token_id", sa.Uuid(), nullable=False),
        sa.Column("dex_id", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["base_token_id"], ["tokens.id"], name="fk_pairs_base_token_id", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["quote_token_id"],
            ["tokens.id"],
            name="fk_pairs_quote_token_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("chain", "pair_address", name="uq_pairs_chain_pair_address"),
        sa.CheckConstraint("length(btrim(chain)) > 0", name="ck_pairs_chain_present"),
        sa.CheckConstraint("length(btrim(pair_address)) > 0", name="ck_pairs_pair_address_present"),
        sa.CheckConstraint("length(btrim(dex_id)) > 0", name="ck_pairs_dex_id_present"),
    )
    op.create_index("ix_pairs_base_token_id", "pairs", ["base_token_id"])
    op.create_index("ix_pairs_quote_token_id", "pairs", ["quote_token_id"])
    op.create_table(
        "collection_runs",
        sa.Column("collection_id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("candidates", sa.Integer(), nullable=False),
        sa.Column("succeeded", sa.Integer(), nullable=False),
        sa.Column("skipped", sa.Integer(), nullable=False),
        sa.Column("failed", sa.Integer(), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('started', 'success', 'partial_success', 'failed')",
            name="ck_collection_runs_status",
        ),
    )
    op.create_index("ix_collection_runs_started_at", "collection_runs", ["started_at"])
    op.create_table(
        "raw_payloads",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("collection_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("request_params", postgresql.JSONB(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("payload_hash", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["collection_id"],
            ["collection_runs.collection_id"],
            name="fk_raw_payloads_collection_id",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_raw_payloads_collection_id", "raw_payloads", ["collection_id"])
    op.create_index("ix_raw_payloads_fetched_at", "raw_payloads", ["fetched_at"])
    op.create_index("ix_raw_payloads_payload_hash", "raw_payloads", ["payload_hash"])
    op.create_table(
        "token_snapshots",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("token_id", sa.Uuid(), nullable=False),
        sa.Column("pair_id", sa.Uuid(), nullable=False),
        sa.Column("collection_id", sa.Uuid(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_timestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column("raw_payload_id", sa.Uuid(), nullable=False),
        sa.Column("normalization_version", sa.Integer(), nullable=False),
        sa.Column("price", sa.Numeric(), nullable=True),
        sa.Column("liquidity", sa.Numeric(), nullable=True),
        sa.ForeignKeyConstraint(
            ["token_id"], ["tokens.id"], name="fk_token_snapshots_token_id", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["pair_id"], ["pairs.id"], name="fk_token_snapshots_pair_id", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["collection_id"],
            ["collection_runs.collection_id"],
            name="fk_token_snapshots_collection_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payloads.id"],
            name="fk_token_snapshots_raw_payload_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "pair_id", "collection_id", name="uq_token_snapshots_pair_collection"
        ),
    )
    op.create_index(
        "ix_token_snapshots_token_captured", "token_snapshots", ["token_id", "captured_at"]
    )
    op.create_index(
        "ix_token_snapshots_pair_captured", "token_snapshots", ["pair_id", "captured_at"]
    )
    op.create_index("ix_token_snapshots_captured_at", "token_snapshots", ["captured_at"])
    op.create_index("ix_token_snapshots_collection_id", "token_snapshots", ["collection_id"])
    op.create_index("ix_token_snapshots_raw_payload_id", "token_snapshots", ["raw_payload_id"])
    op.create_table(
        "snapshot_metrics",
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("window", sa.Text(), nullable=False, quote=True),
        sa.Column("price_change", sa.Numeric(), nullable=True),
        sa.Column("volume", sa.Numeric(), nullable=True),
        sa.Column("buys", sa.Integer(), nullable=True),
        sa.Column("sells", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["token_snapshots.id"],
            name="fk_snapshot_metrics_snapshot_id",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("snapshot_id", "window", name="pk_snapshot_metrics"),
        sa.CheckConstraint(
            "\"window\" IN ('5m', '1h', '6h', '24h')",
            name="ck_snapshot_metrics_window",
        ),
    )
    op.create_table(
        "data_quality_flags",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("field", sa.Text(), nullable=False),
        sa.Column("flag_code", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=True),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["token_snapshots.id"],
            name="fk_data_quality_flags_snapshot_id",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("length(btrim(field)) > 0", name="ck_data_quality_flags_field_present"),
        sa.CheckConstraint(
            "length(btrim(flag_code)) > 0", name="ck_data_quality_flags_flag_code_present"
        ),
        sa.CheckConstraint(
            "length(btrim(severity)) > 0", name="ck_data_quality_flags_severity_present"
        ),
    )
    op.create_index(
        "ix_data_quality_flags_snapshot_id", "data_quality_flags", ["snapshot_id"]
    )
    op.create_table(
        "token_outcomes",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("token_id", sa.Uuid(), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("horizon", sa.Text(), nullable=False),
        sa.Column("liquidity_drop_pct", sa.Numeric(), nullable=True),
        sa.Column("price_drop_pct", sa.Numeric(), nullable=True),
        sa.Column("label", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["token_id"], ["tokens.id"], name="fk_token_outcomes_token_id", ondelete="RESTRICT"
        ),
        sa.CheckConstraint("length(btrim(horizon)) > 0", name="ck_token_outcomes_horizon_present"),
    )
    op.create_index(
        "ix_token_outcomes_token_evaluated", "token_outcomes", ["token_id", "evaluated_at"]
    )
    op.execute(_APPEND_ONLY_FUNCTION)
    op.execute(
        """
        CREATE TRIGGER token_snapshots_reject_update
        BEFORE UPDATE ON token_snapshots
        FOR EACH ROW
        EXECUTE FUNCTION token_snapshots_reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER token_snapshots_reject_delete
        BEFORE DELETE ON token_snapshots
        FOR EACH ROW
        EXECUTE FUNCTION token_snapshots_reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER token_snapshots_reject_truncate
        BEFORE TRUNCATE ON token_snapshots
        FOR EACH STATEMENT
        EXECUTE FUNCTION token_snapshots_reject_mutation()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS token_snapshots_reject_truncate ON token_snapshots")
    op.execute("DROP TRIGGER IF EXISTS token_snapshots_reject_delete ON token_snapshots")
    op.execute("DROP TRIGGER IF EXISTS token_snapshots_reject_update ON token_snapshots")
    op.execute("DROP FUNCTION IF EXISTS token_snapshots_reject_mutation()")
    op.drop_table("token_outcomes")
    op.drop_index("ix_data_quality_flags_snapshot_id", table_name="data_quality_flags")
    op.drop_table("data_quality_flags")
    op.drop_table("snapshot_metrics")
    op.drop_index("ix_token_snapshots_raw_payload_id", table_name="token_snapshots")
    op.drop_index("ix_token_snapshots_collection_id", table_name="token_snapshots")
    op.drop_index("ix_token_snapshots_captured_at", table_name="token_snapshots")
    op.drop_index("ix_token_snapshots_pair_captured", table_name="token_snapshots")
    op.drop_index("ix_token_snapshots_token_captured", table_name="token_snapshots")
    op.drop_table("token_snapshots")
    op.drop_index("ix_raw_payloads_payload_hash", table_name="raw_payloads")
    op.drop_index("ix_raw_payloads_fetched_at", table_name="raw_payloads")
    op.drop_index("ix_raw_payloads_collection_id", table_name="raw_payloads")
    op.drop_table("raw_payloads")
    op.drop_index("ix_collection_runs_started_at", table_name="collection_runs")
    op.drop_table("collection_runs")
    op.drop_index("ix_pairs_quote_token_id", table_name="pairs")
    op.drop_index("ix_pairs_base_token_id", table_name="pairs")
    op.drop_table("pairs")
    op.drop_table("tokens")
