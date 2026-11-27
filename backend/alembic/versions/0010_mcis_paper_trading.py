"""Persist auditable MCIS evaluations and paper-trading state transitions.

Revision ID: 0010_mcis_paper_trading
Revises: 0009_collection_sampling
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_mcis_paper_trading"
down_revision: str | None = "0009_collection_sampling"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mcis_evaluations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("risk_status", sa.Text(), nullable=False),
        sa.Column("score_version", sa.Text(), nullable=False),
        sa.Column("data_quality", sa.Text(), nullable=False),
        sa.Column("components", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "decision IN ('BUY', 'WATCH', 'REJECT')", name="ck_mcis_evaluations_decision"
        ),
        sa.CheckConstraint(
            "risk_status IN ('PASS', 'UNKNOWN', 'REJECT')", name="ck_mcis_evaluations_risk"
        ),
        sa.CheckConstraint(
            "score IS NULL OR score BETWEEN 0 AND 100", name="ck_mcis_evaluations_score"
        ),
        sa.ForeignKeyConstraint(["snapshot_id"], ["token_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_mcis_evaluations_token_evaluated", "mcis_evaluations", ["token_id", "evaluated_at"]
    )
    op.create_index(
        "ix_mcis_evaluations_snapshot_version", "mcis_evaluations", ["snapshot_id", "score_version"]
    )
    op.create_table(
        "paper_trades",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_id", sa.Uuid(), nullable=False),
        sa.Column("evaluation_id", sa.Uuid(), nullable=False),
        sa.Column("entry_snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("exit_snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("size_sol", sa.Numeric(), nullable=False),
        sa.Column("sol_usd_price", sa.Numeric(), nullable=False),
        sa.Column("fee_bps_per_side", sa.Numeric(), nullable=False),
        sa.Column("entry_price_usd", sa.Numeric(), nullable=False),
        sa.Column("exit_price_usd", sa.Numeric(), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fees_usd", sa.Numeric(), nullable=True),
        sa.Column("net_pnl_usd", sa.Numeric(), nullable=True),
        sa.CheckConstraint("status IN ('OPEN', 'CLOSED')", name="ck_paper_trades_status"),
        sa.CheckConstraint("size_sol > 0 AND size_sol <= 0.05", name="ck_paper_trades_size"),
        sa.CheckConstraint("entry_price_usd > 0", name="ck_paper_trades_entry_price"),
        sa.ForeignKeyConstraint(["entry_snapshot_id"], ["token_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["evaluation_id"], ["mcis_evaluations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["exit_snapshot_id"], ["token_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_paper_trades_status_opened", "paper_trades", ["status", "opened_at"])
    op.create_table(
        "paper_trade_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("trade_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint("event_type IN ('OPENED', 'CLOSED')", name="ck_paper_trade_events_type"),
        sa.ForeignKeyConstraint(["trade_id"], ["paper_trades.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_paper_trade_events_trade_recorded", "paper_trade_events", ["trade_id", "recorded_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_paper_trade_events_trade_recorded", table_name="paper_trade_events")
    op.drop_table("paper_trade_events")
    op.drop_index("ix_paper_trades_status_opened", table_name="paper_trades")
    op.drop_table("paper_trades")
    op.drop_index("ix_mcis_evaluations_snapshot_version", table_name="mcis_evaluations")
    op.drop_index("ix_mcis_evaluations_token_evaluated", table_name="mcis_evaluations")
    op.drop_table("mcis_evaluations")
