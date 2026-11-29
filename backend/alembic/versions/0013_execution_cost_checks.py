"""Store manual execution-cost quote checks as append-only evidence.

Revision ID: 0013_execution_cost_checks
Revises: 0012_market_candles
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013_execution_cost_checks"
down_revision: str | None = "0012_market_candles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "execution_cost_checks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("quote_observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reference_price_usd", sa.Numeric(), nullable=False),
        sa.Column("sol_usd_price", sa.Numeric(), nullable=False),
        sa.Column("buy_size_sol", sa.Numeric(), nullable=False),
        sa.Column("buy_quote_tokens", sa.Numeric(), nullable=False),
        sa.Column("sell_quote_sol", sa.Numeric(), nullable=False),
        sa.Column("fee_bps_per_side", sa.Numeric(), nullable=False),
        sa.Column("network_cost_sol_per_side", sa.Numeric(), nullable=False),
        sa.Column("maximum_allowed_bps", sa.Numeric(), nullable=False),
        sa.Column("buy_price_impact_bps", sa.Numeric(), nullable=False),
        sa.Column("sell_price_impact_bps", sa.Numeric(), nullable=False),
        sa.Column("round_trip_fee_bps", sa.Numeric(), nullable=False),
        sa.Column("round_trip_network_cost_bps", sa.Numeric(), nullable=False),
        sa.Column("estimated_round_trip_cost_bps", sa.Numeric(), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.CheckConstraint("source = 'axiom_manual'", name="ck_execution_cost_checks_source"),
        sa.CheckConstraint("buy_size_sol > 0 AND buy_size_sol <= 0.05",
                           name="ck_execution_cost_checks_size"),
        sa.CheckConstraint("reference_price_usd > 0 AND sol_usd_price > 0",
                           name="ck_execution_cost_checks_prices"),
        sa.CheckConstraint("buy_quote_tokens > 0 AND sell_quote_sol > 0",
                           name="ck_execution_cost_checks_quotes"),
        sa.CheckConstraint("fee_bps_per_side >= 0 AND network_cost_sol_per_side >= 0",
                           name="ck_execution_cost_checks_costs_nonnegative"),
        sa.CheckConstraint("maximum_allowed_bps >= 0", name="ck_execution_cost_checks_limit"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["token_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_execution_cost_checks_snapshot_checked",
        "execution_cost_checks",
        ["snapshot_id", "checked_at"],
    )
    op.create_index(
        "ix_execution_cost_checks_token_checked",
        "execution_cost_checks",
        ["token_id", "checked_at"],
    )
    op.execute("""
        CREATE FUNCTION execution_cost_checks_reject_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'execution_cost_checks is append-only';
        END;
        $$;
    """)
    for event, granularity in (("UPDATE", "ROW"), ("DELETE", "ROW"), ("TRUNCATE", "STATEMENT")):
        op.execute(f"""
            CREATE TRIGGER execution_cost_checks_reject_{event.lower()}
            BEFORE {event} ON execution_cost_checks
            FOR EACH {granularity}
            EXECUTE FUNCTION execution_cost_checks_reject_mutation()
        """)


def downgrade() -> None:
    for event in ("truncate", "delete", "update"):
        op.execute(
            f"DROP TRIGGER IF EXISTS execution_cost_checks_reject_{event} ON execution_cost_checks"
        )
    op.execute("DROP FUNCTION IF EXISTS execution_cost_checks_reject_mutation()")
    op.drop_index("ix_execution_cost_checks_token_checked", table_name="execution_cost_checks")
    op.drop_index("ix_execution_cost_checks_snapshot_checked", table_name="execution_cost_checks")
    op.drop_table("execution_cost_checks")
