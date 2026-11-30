from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

from sqlalchemy.dialects import postgresql

from meme_coin_intelligence.research.export import fetch_research_rows, research_query


def test_research_query_joins_asof_evidence_on_the_same_snapshot() -> None:
    start = datetime(2026, 11, 30, tzinfo=UTC)
    query = research_query(start, start + timedelta(days=1))
    compiled = str(query.compile(dialect=postgresql.dialect()))
    assert "LEFT OUTER JOIN LATERAL" in compiled
    assert "execution_cost_checks.snapshot_id = token_snapshots.id" in compiled
    assert "execution_cost_checks.buy_size_sol" in compiled
    assert "mcis_evaluations.snapshot_id = token_snapshots.id" in compiled
    assert "token_snapshots.available_at" in compiled


def test_unknown_evidence_stays_unknown_and_complete_evidence_has_ready_time() -> None:
    observed = datetime(2026, 11, 30, tzinfo=UTC)
    fields = dict(
        token_address="mint",
        pair_address="pair",
        observed_at=observed,
        price_usd=Decimal("1"),
        liquidity_usd=Decimal("20000"),
        volume_5m_usd=Decimal("1000"),
        buys_5m=7,
        sells_5m=3,
    )
    session = MagicMock()
    session.execute.return_value.mappings.return_value = [
        {
            **fields,
            "evaluated_at": None,
            "risk_status": None,
            "data_quality": None,
            "components": None,
            "checked_at": None,
            "passed": None,
        },
        {
            **fields,
            "evaluated_at": observed + timedelta(seconds=12),
            "risk_status": "PASS",
            "data_quality": "COMPLETE",
            "components": {"security": 20},
            "checked_at": observed + timedelta(seconds=20),
            "passed": True,
        },
    ]
    unknown, complete = fetch_research_rows(session, observed, observed + timedelta(days=1))
    assert (unknown.security_pass, unknown.execution_cost_pass, unknown.decision_ready_at) == (
        None,
        None,
        None,
    )
    assert complete.security_pass is True
    assert complete.decision_ready_at == observed + timedelta(seconds=20)


def test_legacy_partial_security_cannot_export_as_pass() -> None:
    observed = datetime(2026, 11, 30, tzinfo=UTC)
    session = MagicMock()
    session.execute.return_value.mappings.return_value = [{
        "token_address": "mint", "pair_address": "pool", "observed_at": observed,
        "price_usd": Decimal("1"), "liquidity_usd": Decimal("20000"),
        "volume_5m_usd": Decimal("1000"), "buys_5m": 7, "sells_5m": 3,
        "evaluated_at": observed + timedelta(seconds=10), "risk_status": "PASS",
        "data_quality": "COMPLETE", "components": {"security": 15},
        "checked_at": observed + timedelta(seconds=20), "passed": True,
    }]
    row = fetch_research_rows(session, observed, observed + timedelta(days=1))[0]
    assert row.security_pass is None
    assert row.decision_ready_at is None
