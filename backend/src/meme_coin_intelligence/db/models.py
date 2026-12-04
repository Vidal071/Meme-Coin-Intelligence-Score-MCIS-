"""Research tables.

Market numbers have no server default. NULL means the source omitted the value.
`token_snapshots` rows are insert-only; the database rejects UPDATE and DELETE.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from meme_coin_intelligence.db.base import Base

_WINDOWS = "('5m', '1h', '6h', '24h')"
_RUN_STATUSES = "('started', 'success', 'partial_success', 'failed', 'skipped')"


class Token(Base):
    __tablename__ = "tokens"
    __table_args__ = (
        UniqueConstraint("chain", "address", name="uq_tokens_chain_address"),
        CheckConstraint("length(btrim(chain)) > 0", name="ck_tokens_chain_present"),
        CheckConstraint("length(btrim(address)) > 0", name="ck_tokens_address_present"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    chain: Mapped[str] = mapped_column(Text, nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)


class Pair(Base):
    __tablename__ = "pairs"
    __table_args__ = (
        UniqueConstraint("chain", "pair_address", name="uq_pairs_chain_pair_address"),
        CheckConstraint("length(btrim(chain)) > 0", name="ck_pairs_chain_present"),
        CheckConstraint("length(btrim(pair_address)) > 0", name="ck_pairs_pair_address_present"),
        CheckConstraint("length(btrim(dex_id)) > 0", name="ck_pairs_dex_id_present"),
        CheckConstraint(
            "pair_type IN ('bonding_curve', 'amm', 'unknown')",
            name="ck_pairs_pair_type",
        ),
        Index("ix_pairs_base_token_id", "base_token_id"),
        Index("ix_pairs_quote_token_id", "quote_token_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    chain: Mapped[str] = mapped_column(Text, nullable=False)
    pair_address: Mapped[str] = mapped_column(Text, nullable=False)
    base_token_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tokens.id", ondelete="RESTRICT"), nullable=False
    )
    quote_token_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tokens.id", ondelete="RESTRICT"), nullable=False
    )
    dex_id: Mapped[str] = mapped_column(Text, nullable=False)
    pair_type: Mapped[str] = mapped_column(
        Text, nullable=False, default="unknown", server_default="unknown"
    )


class CollectionRun(Base):
    __tablename__ = "collection_runs"
    __table_args__ = (
        CheckConstraint(f"status IN {_RUN_STATUSES}", name="ck_collection_runs_status"),
        CheckConstraint(
            "collector_interval_seconds IS NULL OR collector_interval_seconds > 0",
            name="ck_collection_runs_interval_positive",
        ),
        CheckConstraint(
            "config_version IS NULL OR length(btrim(config_version)) > 0",
            name="ck_collection_runs_config_version_present",
        ),
        Index("ix_collection_runs_started_at", "started_at"),
    )

    collection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    candidates: Mapped[int] = mapped_column(Integer, nullable=False)
    succeeded: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment=(
            "Addresses whose pair response contained at least one pair. A pair already stored "
            "for the same collection still counts as succeeded."
        ),
    )
    skipped: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment=(
            "Profiles that were not requested, plus requested addresses whose response "
            "contained no pair (no_pairs_returned)."
        ),
    )
    failed: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment=(
            "Technical failures only: timeout, parse error, HTTP error, persist error, "
            "or addresses left unprocessed by shutdown."
        ),
    )
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    collector_interval_seconds: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    config_version: Mapped[str | None] = mapped_column(Text, nullable=True)


class RawPayload(Base):
    __tablename__ = "raw_payloads"
    __table_args__ = (
        UniqueConstraint(
            "collection_id",
            "endpoint",
            "request_params",
            name="uq_raw_payloads_collection_endpoint_params",
        ),
        Index("ix_raw_payloads_collection_id", "collection_id"),
        Index("ix_raw_payloads_fetched_at", "fetched_at"),
        Index("ix_raw_payloads_payload_hash", "payload_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    collection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("collection_runs.collection_id", ondelete="RESTRICT"),
        nullable=False,
    )
    source: Mapped[str] = mapped_column(Text, nullable=False)
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    request_params: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False)
    payload_hash: Mapped[str] = mapped_column(Text, nullable=False)


class DiscoveryReferencePoll(Base):
    """Independent sampled feed page, including unsuccessful requests."""

    __tablename__ = "discovery_reference_polls"
    __table_args__ = (
        CheckConstraint("page BETWEEN 1 AND 10", name="ck_reference_page"),
        CheckConstraint("status IN ('success', 'failed')", name="ck_reference_status"),
        Index("ix_reference_polls_observed", "observed_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    page: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[Any | None] = mapped_column(JSONB, nullable=True)


class DiscoveryReferencePool(Base):
    """One pair in one successful reference poll; repeated observations are retained."""

    __tablename__ = "discovery_reference_pools"
    __table_args__ = (
        UniqueConstraint("poll_id", "pair_address", name="uq_reference_poll_pair"),
        Index("ix_reference_pools_pair", "pair_address"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    poll_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("discovery_reference_polls.id", ondelete="RESTRICT"),
        nullable=False,
    )
    pair_address: Mapped[str] = mapped_column(Text, nullable=False)
    pool_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class TokenSnapshot(Base):
    __tablename__ = "token_snapshots"
    __table_args__ = (
        UniqueConstraint("pair_id", "collection_id", name="uq_token_snapshots_pair_collection"),
        Index("ix_token_snapshots_token_captured", "token_id", "captured_at"),
        Index("ix_token_snapshots_pair_captured", "pair_id", "captured_at"),
        Index("ix_token_snapshots_captured_at", "captured_at"),
        Index("ix_token_snapshots_available_at", "available_at"),
        Index("ix_token_snapshots_collection_id", "collection_id"),
        Index("ix_token_snapshots_raw_payload_id", "raw_payload_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    token_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tokens.id", ondelete="RESTRICT"), nullable=False
    )
    pair_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("pairs.id", ondelete="RESTRICT"), nullable=False
    )
    collection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("collection_runs.collection_id", ondelete="RESTRICT"),
        nullable=False,
    )
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # NULL for historical rows; no trustworthy availability time was recorded.
    available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    raw_payload_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("raw_payloads.id", ondelete="RESTRICT"), nullable=False
    )
    normalization_version: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    liquidity: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    pair_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class MarketCandle(Base):
    """Append-only one-minute OHLCV observations from a market-data provider."""

    __tablename__ = "market_candles"
    __table_args__ = (
        CheckConstraint("interval = '1m'", name="ck_market_candles_interval"),
        CheckConstraint("normalization_version > 0", name="ck_market_candles_version_positive"),
        UniqueConstraint(
            "collection_id", "pair_id", "interval", "opened_at",
            name="uq_market_candles_collection_pair_open",
        ),
        Index("ix_market_candles_pair_open", "pair_id", "opened_at"),
        Index("ix_market_candles_token_open", "token_id", "opened_at"),
        Index("ix_market_candles_raw_payload_id", "raw_payload_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    token_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tokens.id", ondelete="RESTRICT"), nullable=False
    )
    pair_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("pairs.id", ondelete="RESTRICT"), nullable=False
    )
    collection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("collection_runs.collection_id", ondelete="RESTRICT"),
        nullable=False,
    )
    raw_payload_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("raw_payloads.id", ondelete="RESTRICT"), nullable=False
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    interval: Mapped[str] = mapped_column(Text, nullable=False)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    open: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    high: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    low: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    close: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    volume: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    quality_flags: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    normalization_version: Mapped[int] = mapped_column(Integer, nullable=False)


class ExecutionCostCheck(Base):
    """Append-only record of an operator-entered quote cost estimate."""

    __tablename__ = "execution_cost_checks"
    __table_args__ = (
        CheckConstraint("source = 'axiom_manual'", name="ck_execution_cost_checks_source"),
        CheckConstraint("buy_size_sol > 0 AND buy_size_sol <= 0.05",
                        name="ck_execution_cost_checks_size"),
        CheckConstraint("reference_price_usd > 0 AND sol_usd_price > 0",
                        name="ck_execution_cost_checks_prices"),
        CheckConstraint("buy_quote_tokens > 0 AND sell_quote_sol > 0",
                        name="ck_execution_cost_checks_quotes"),
        CheckConstraint("fee_bps_per_side >= 0 AND network_cost_sol_per_side >= 0",
                        name="ck_execution_cost_checks_costs_nonnegative"),
        CheckConstraint("maximum_allowed_bps >= 0", name="ck_execution_cost_checks_limit"),
        Index("ix_execution_cost_checks_snapshot_checked", "snapshot_id", "checked_at"),
        Index("ix_execution_cost_checks_token_checked", "token_id", "checked_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    token_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tokens.id", ondelete="RESTRICT"), nullable=False
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("token_snapshots.id", ondelete="RESTRICT"), nullable=False
    )
    source: Mapped[str] = mapped_column(Text, nullable=False)
    quote_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reference_price_usd: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    sol_usd_price: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    buy_size_sol: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    buy_quote_tokens: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    sell_quote_sol: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    fee_bps_per_side: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    network_cost_sol_per_side: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    maximum_allowed_bps: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    buy_price_impact_bps: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    sell_price_impact_bps: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    round_trip_fee_bps: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    round_trip_network_cost_bps: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    estimated_round_trip_cost_bps: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)


class TokenSecuritySnapshot(Base):
    """Append-only link from a token and collection run to provider security evidence."""

    __tablename__ = "token_security_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "token_id", "provider", "collection_id",
            name="uq_token_security_token_provider_collection",
        ),
        CheckConstraint("length(btrim(provider)) > 0", name="ck_token_security_provider_present"),
        CheckConstraint(
            "normalization_version > 0", name="ck_token_security_normalization_positive"
        ),
        Index("ix_token_security_token_captured", "token_id", "captured_at"),
        Index("ix_token_security_collection_id", "collection_id"),
        Index("ix_token_security_raw_payload_id", "raw_payload_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    token_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tokens.id", ondelete="RESTRICT"), nullable=False
    )
    collection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("collection_runs.collection_id", ondelete="RESTRICT"),
        nullable=False,
    )
    raw_payload_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("raw_payloads.id", ondelete="RESTRICT"), nullable=False
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    normalization_version: Mapped[int] = mapped_column(Integer, nullable=False)
    normalized_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class SnapshotMetric(Base):
    __tablename__ = "snapshot_metrics"
    __table_args__ = (
        CheckConstraint(
            f'"window" IN {_WINDOWS}',
            name="ck_snapshot_metrics_window",
        ),
    )

    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("token_snapshots.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    window: Mapped[str] = mapped_column("window", Text, primary_key=True, quote=True)
    price_change: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    volume: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    buys: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sells: Mapped[int | None] = mapped_column(Integer, nullable=True)


class DataQualityFlag(Base):
    __tablename__ = "data_quality_flags"
    __table_args__ = (
        CheckConstraint("length(btrim(field)) > 0", name="ck_data_quality_flags_field_present"),
        CheckConstraint(
            "length(btrim(flag_code)) > 0", name="ck_data_quality_flags_flag_code_present"
        ),
        CheckConstraint(
            "length(btrim(severity)) > 0", name="ck_data_quality_flags_severity_present"
        ),
        Index("ix_data_quality_flags_snapshot_id", "snapshot_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("token_snapshots.id", ondelete="RESTRICT"), nullable=False
    )
    field: Mapped[str] = mapped_column(Text, nullable=False)
    flag_code: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


class TokenRole(Base):
    """Side on which a token has been seen. `both` means base and quote."""

    __tablename__ = "token_roles"
    __table_args__ = (
        CheckConstraint("role IN ('base', 'quote', 'both')", name="ck_token_roles_role"),
    )

    token_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tokens.id", ondelete="RESTRICT"), primary_key=True
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)


class TokenPrimaryPair(Base):
    """One active primary-pair decision per token and collection. Insert only."""

    __tablename__ = "token_primary_pairs"
    __table_args__ = (
        UniqueConstraint(
            "token_id", "collection_id", name="uq_token_primary_pairs_token_collection"
        ),
        CheckConstraint(
            "status IN ('selected', 'unresolved')",
            name="ck_token_primary_pairs_status",
        ),
        CheckConstraint("length(btrim(rule)) > 0", name="ck_token_primary_pairs_rule"),
        CheckConstraint(
            "length(btrim(decision_reason)) > 0",
            name="ck_token_primary_pairs_decision_reason",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    token_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tokens.id", ondelete="RESTRICT"), nullable=False
    )
    collection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("collection_runs.collection_id", ondelete="RESTRICT"),
        nullable=False,
    )
    pair_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("pairs.id", ondelete="RESTRICT"), nullable=True
    )
    pair_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    rule: Mapped[str] = mapped_column(Text, nullable=False)
    decision_reason: Mapped[str] = mapped_column(Text, nullable=False)
    liquidity_known: Mapped[bool] = mapped_column(Boolean, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TokenOutcome(Base):
    __tablename__ = "token_outcomes"
    __table_args__ = (
        CheckConstraint("length(btrim(horizon)) > 0", name="ck_token_outcomes_horizon_present"),
        Index("ix_token_outcomes_token_evaluated", "token_id", "evaluated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    token_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tokens.id", ondelete="RESTRICT"), nullable=False
    )
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    horizon: Mapped[str] = mapped_column(Text, nullable=False)
    liquidity_drop_pct: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    price_drop_pct: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    label: Mapped[str | None] = mapped_column(Text, nullable=True)


class MCISEvaluation(Base):
    """Append-only evaluation output for a specific market snapshot."""

    __tablename__ = "mcis_evaluations"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('BUY', 'WATCH', 'REJECT')", name="ck_mcis_evaluations_decision"
        ),
        CheckConstraint(
            "risk_status IN ('PASS', 'UNKNOWN', 'REJECT')", name="ck_mcis_evaluations_risk"
        ),
        CheckConstraint(
            "score IS NULL OR score BETWEEN 0 AND 100", name="ck_mcis_evaluations_score"
        ),
        Index("ix_mcis_evaluations_token_evaluated", "token_id", "evaluated_at"),
        Index("ix_mcis_evaluations_snapshot_version", "snapshot_id", "score_version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    token_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tokens.id", ondelete="RESTRICT"), nullable=False
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("token_snapshots.id", ondelete="RESTRICT"), nullable=False
    )
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    risk_status: Mapped[str] = mapped_column(Text, nullable=False)
    score_version: Mapped[str] = mapped_column(Text, nullable=False)
    data_quality: Mapped[str] = mapped_column(Text, nullable=False)
    components: Mapped[dict] = mapped_column(JSONB, nullable=False)
    reasons: Mapped[list] = mapped_column(JSONB, nullable=False)
    warnings: Mapped[list] = mapped_column(JSONB, nullable=False)


class PaperTrade(Base):
    """Paper-only position, linked to its qualifying MCIS evaluation."""

    __tablename__ = "paper_trades"
    __table_args__ = (
        CheckConstraint("status IN ('OPEN', 'CLOSED')", name="ck_paper_trades_status"),
        CheckConstraint("size_sol > 0 AND size_sol <= 0.05", name="ck_paper_trades_size"),
        CheckConstraint("entry_price_usd > 0", name="ck_paper_trades_entry_price"),
        Index("ix_paper_trades_status_opened", "status", "opened_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    token_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tokens.id", ondelete="RESTRICT"), nullable=False
    )
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("mcis_evaluations.id", ondelete="RESTRICT"), nullable=False
    )
    entry_snapshot_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("token_snapshots.id", ondelete="RESTRICT"), nullable=False
    )
    exit_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("token_snapshots.id", ondelete="RESTRICT"), nullable=True
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    size_sol: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    sol_usd_price: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    fee_bps_per_side: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    entry_price_usd: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    exit_price_usd: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fees_usd: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    net_pnl_usd: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)


class PaperTradeEvent(Base):
    """Append-only audit events for paper position state transitions."""

    __tablename__ = "paper_trade_events"
    __table_args__ = (
        CheckConstraint("event_type IN ('OPENED', 'CLOSED')", name="ck_paper_trade_events_type"),
        Index("ix_paper_trade_events_trade_recorded", "trade_id", "recorded_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    trade_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("paper_trades.id", ondelete="RESTRICT"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, nullable=False)
