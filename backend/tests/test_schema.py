"""Schema constraints for the research tables."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from meme_coin_intelligence.analytics.candles import MinuteCandle
from meme_coin_intelligence.collectors.source import FetchResult
from meme_coin_intelligence.core.config import Settings
from meme_coin_intelligence.db.models import (
    CollectionRun,
    ExecutionCostCheck,
    MarketCandle,
    Pair,
    RawPayload,
    SnapshotMetric,
    Token,
    TokenOutcome,
    TokenPrimaryPair,
    TokenRole,
    TokenSecuritySnapshot,
    TokenSnapshot,
)
from meme_coin_intelligence.db.session import create_db_engine
from meme_coin_intelligence.repositories.collection_store import SqlCollectionStore
from meme_coin_intelligence.research.export import fetch_research_rows

_CAPTURED_AT = datetime(2026, 11, 2, 7, 0, tzinfo=UTC)


@pytest.fixture
def db(test_settings: Settings):
    engine = create_db_engine(test_settings.database_url)
    connection = engine.connect()
    transaction = connection.begin()
    try:
        yield connection
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()


def test_collection_run_id_is_unique(db: Connection) -> None:
    run_id = uuid.uuid4()
    _insert_run(db, run_id, "success")
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            _insert_run(db, run_id, "failed")


def test_legacy_snapshot_availability_is_unknown(db: Connection) -> None:
    graph = _seed_snapshot(db)
    row = db.execute(
        select(TokenSnapshot.available_at).where(TokenSnapshot.id == graph["snapshot_id"])
    ).scalar_one()
    assert row is None


def test_research_export_queries_primary_market_with_unknown_evidence(db: Connection) -> None:
    graph = _seed_snapshot(db, price=Decimal("1"), liquidity=Decimal("20000"),
                           available_at=_CAPTURED_AT)
    db.execute(insert(TokenPrimaryPair).values(
        id=uuid.uuid4(), token_id=graph["token_id"], pair_id=graph["pair_id"],
        collection_id=graph["collection_id"], pair_address="test-pair",
        status="selected", rule="base_liquidity_v2", decision_reason="test",
        liquidity_known=True, recorded_at=_CAPTURED_AT,
    ))
    with Session(bind=db) as session:
        rows = fetch_research_rows(
            session, _CAPTURED_AT, _CAPTURED_AT + timedelta(days=1)
        )
    assert len(rows) == 1
    assert rows[0].price_usd == Decimal("1")
    assert rows[0].security_pass is None
    assert rows[0].execution_cost_pass is None
    assert rows[0].decision_ready_at is None


def test_closed_collection_status_rejects_an_unknown_value(db: Connection) -> None:
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            _insert_run(db, uuid.uuid4(), "finished")


def test_pair_type_rejects_an_undocumented_label(db: Connection) -> None:
    base_id = _insert_token(db)
    quote_id = _insert_token(db)
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            _insert_pair(db, base_id, quote_id, pair_type="orderbook")


def test_token_role_rejects_an_unknown_side(db: Connection) -> None:
    token_id = _insert_token(db)
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.execute(insert(TokenRole).values(token_id=token_id, role="trader"))


def test_token_chain_address_is_unique(db: Connection) -> None:
    address = f"mint-{uuid.uuid4().hex}"
    _insert_token(db, address=address)
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            _insert_token(db, address=address)


def test_pair_chain_and_pair_address_are_unique(db: Connection) -> None:
    base_id = _insert_token(db)
    quote_id = _insert_token(db)
    pair_address = f"pair-{uuid.uuid4().hex}"
    _insert_pair(db, base_id, quote_id, pair_address=pair_address)
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            _insert_pair(db, base_id, quote_id, pair_address=pair_address)


def test_security_evidence_is_append_only_and_keeps_unknown_fields_null(db: Connection) -> None:
    graph = _seed_snapshot(db)
    evidence_id = uuid.uuid4()
    db.execute(
        insert(TokenSecuritySnapshot).values(
            id=evidence_id,
            token_id=graph["token_id"],
            collection_id=graph["collection_id"],
            raw_payload_id=graph["raw_payload_id"],
            provider="rugcheck",
            captured_at=_CAPTURED_AT,
            normalization_version=1,
            normalized_evidence=None,
        )
    )
    row = db.execute(
        select(TokenSecuritySnapshot.normalized_evidence).where(
            TokenSecuritySnapshot.id == evidence_id
        )
    ).one()
    assert row.normalized_evidence is None
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(
                update(TokenSecuritySnapshot)
                .where(TokenSecuritySnapshot.id == evidence_id)
                .values(provider="changed")
            )


def test_market_candle_is_append_only_and_keeps_missing_values_null(db: Connection) -> None:
    graph = _seed_snapshot(db)
    candle_id = uuid.uuid4()
    db.execute(
        insert(MarketCandle).values(
            id=candle_id,
            token_id=graph["token_id"],
            pair_id=graph["pair_id"],
            collection_id=graph["collection_id"],
            raw_payload_id=graph["raw_payload_id"],
            provider="geckoterminal",
            interval="1m",
            opened_at=_CAPTURED_AT,
            observed_at=_CAPTURED_AT,
            open=Decimal("-1"),
            high=None,
            low=None,
            close=None,
            volume=None,
            quality_flags=["open_negative", "high_missing_or_invalid"],
            normalization_version=1,
        )
    )
    row = db.execute(
        select(
            MarketCandle.open,
            MarketCandle.high,
            MarketCandle.close,
            MarketCandle.quality_flags,
        ).where(MarketCandle.id == candle_id)
    ).one()
    assert row.open == Decimal("-1")
    assert row.high is None and row.close is None
    assert row.quality_flags == ["open_negative", "high_missing_or_invalid"]
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(
                update(MarketCandle).where(MarketCandle.id == candle_id).values(close=1)
            )


def test_execution_cost_check_is_append_only_and_preserves_manual_inputs(db: Connection) -> None:
    graph = _seed_snapshot(db)
    check_id = uuid.uuid4()
    db.execute(
        insert(ExecutionCostCheck).values(
            id=check_id,
            token_id=graph["token_id"],
            snapshot_id=graph["snapshot_id"],
            source="axiom_manual",
            quote_observed_at=_CAPTURED_AT,
            checked_at=_CAPTURED_AT,
            reference_price_usd=Decimal("2"),
            sol_usd_price=Decimal("100"),
            buy_size_sol=Decimal("0.05"),
            buy_quote_tokens=Decimal("2.5"),
            sell_quote_sol=Decimal("0.0495"),
            fee_bps_per_side=Decimal("100"),
            network_cost_sol_per_side=Decimal("0.001"),
            maximum_allowed_bps=Decimal("500"),
            buy_price_impact_bps=Decimal("0"),
            sell_price_impact_bps=Decimal("100"),
            round_trip_fee_bps=Decimal("200"),
            round_trip_network_cost_bps=Decimal("400"),
            estimated_round_trip_cost_bps=Decimal("700"),
            passed=False,
        )
    )
    row = db.execute(
        select(
            ExecutionCostCheck.source,
            ExecutionCostCheck.estimated_round_trip_cost_bps,
            ExecutionCostCheck.passed,
        ).where(ExecutionCostCheck.id == check_id)
    ).one()
    assert row.source == "axiom_manual"
    assert row.estimated_round_trip_cost_bps == Decimal("700")
    assert row.passed is False
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(
                update(ExecutionCostCheck)
                .where(ExecutionCostCheck.id == check_id)
                .values(passed=True)
            )


def test_collection_store_links_minute_candles_to_raw_provider_response(db: Connection) -> None:
    graph = _seed_snapshot(db)
    token_address = db.execute(
        select(Token.address).where(Token.id == graph["token_id"])
    ).scalar_one()
    pair_address = db.execute(
        select(Pair.pair_address).where(Pair.id == graph["pair_id"])
    ).scalar_one()
    candle = MinuteCandle(
        opened_at=_CAPTURED_AT,
        open=Decimal("1"),
        high=Decimal("2"),
        low=Decimal("0.5"),
        close=Decimal("1.5"),
        volume=Decimal("10"),
        quality_flags=(),
    )
    store = SqlCollectionStore(Session(bind=db))
    count = store.save_candles(
        graph["collection_id"],
        token_address,
        pair_address,
        graph["raw_payload_id"],
        _CAPTURED_AT,
        [candle],
    )
    assert count == 1
    assert store.save_candles(
        graph["collection_id"],
        token_address,
        pair_address,
        graph["raw_payload_id"],
        _CAPTURED_AT,
        [candle],
    ) == 0
    row = db.execute(
        select(MarketCandle.provider, MarketCandle.close, MarketCandle.quality_flags).where(
            MarketCandle.token_id == graph["token_id"]
        )
    ).one()
    assert row.provider == "geckoterminal"
    assert row.close == Decimal("1.5")
    assert row.quality_flags is None


def test_collection_store_links_raw_rugcheck_payload_to_token_evidence(db: Connection) -> None:
    run_id = uuid.uuid4()
    _insert_run(db, run_id, "started")
    token_address = f"mint-{uuid.uuid4().hex}"
    from sqlalchemy.orm import Session

    store = SqlCollectionStore(Session(bind=db))
    fetched = FetchResult(
        endpoint=f"/v1/tokens/{token_address}/report",
        request_params={"mint": token_address},
        http_status=200,
        raw_body=b'{"score":12}',
        parsed={"score": 12},
        parse_error=None,
        transport_error=None,
    )
    saved = store.save_response(run_id, fetched, _CAPTURED_AT, source="rugcheck")
    assert store.save_security_evidence(
        run_id, token_address, saved.raw_payload_id, _CAPTURED_AT, provider="rugcheck"
    )
    assert not store.save_security_evidence(
        run_id, token_address, saved.raw_payload_id, _CAPTURED_AT, provider="rugcheck"
    )
    token_id = db.execute(select(Token.id).where(Token.address == token_address)).scalar_one()
    source = db.execute(select(RawPayload.source).where(RawPayload.id == saved.raw_payload_id))
    assert source.scalar_one() == "rugcheck"
    evidence = db.execute(
        select(
            TokenSecuritySnapshot.raw_payload_id,
            TokenSecuritySnapshot.normalized_evidence,
        ).where(TokenSecuritySnapshot.token_id == token_id)
    ).one()
    assert evidence.raw_payload_id == saved.raw_payload_id
    assert evidence.normalized_evidence is None


def test_snapshot_pair_and_collection_are_unique(db: Connection) -> None:
    graph = _seed_snapshot(db)
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            _insert_snapshot(db, graph, snapshot_id=uuid.uuid4())


def test_pair_rejects_unknown_base_token(db: Connection) -> None:
    quote_id = _insert_token(db)
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            _insert_pair(db, uuid.uuid4(), quote_id)


def test_metric_rejects_unknown_snapshot(db: Connection) -> None:
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.execute(
                text(
                    """
                    INSERT INTO snapshot_metrics (snapshot_id, "window", volume)
                    VALUES (:snapshot_id, '5m', NULL)
                    """
                ),
                {"snapshot_id": uuid.uuid4()},
            )


def test_market_numbers_are_nullable_without_zero_default(db: Connection) -> None:
    defaults = db.execute(
        text(
            """
            SELECT table_name, column_name, column_default, is_nullable
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND (
                (table_name = 'token_snapshots' AND column_name IN ('price', 'liquidity'))
                OR (
                    table_name = 'snapshot_metrics'
                    AND column_name IN ('price_change', 'volume', 'buys', 'sells')
                )
                OR (
                    table_name = 'token_outcomes'
                    AND column_name IN ('liquidity_drop_pct', 'price_drop_pct', 'label')
                )
              )
            """
        )
    ).all()
    assert defaults
    for row in defaults:
        assert row.column_default is None
        assert row.is_nullable == "YES"

    graph = _seed_snapshot(db, price=None, liquidity=None)
    stored = db.execute(
        select(TokenSnapshot.price, TokenSnapshot.liquidity).where(
            TokenSnapshot.id == graph["snapshot_id"]
        )
    ).one()
    assert stored.price is None
    assert stored.liquidity is None

    metric = db.execute(
        text(
            """
            SELECT price_change, volume, buys, sells
            FROM snapshot_metrics
            WHERE snapshot_id = :snapshot_id AND "window" = '5m'
            """
        ),
        {"snapshot_id": graph["snapshot_id"]},
    ).one()
    assert metric.price_change is None
    assert metric.volume is None
    assert metric.buys is None
    assert metric.sells is None


def test_negative_price_is_stored_on_insert(db: Connection) -> None:
    graph = _seed_snapshot(db, price=Decimal("-1"), liquidity=Decimal("-5"))
    stored = db.execute(
        select(TokenSnapshot.price, TokenSnapshot.liquidity).where(
            TokenSnapshot.id == graph["snapshot_id"]
        )
    ).one()
    assert stored.price == Decimal("-1")
    assert stored.liquidity == Decimal("-5")


def test_token_snapshots_reject_update_and_delete(db: Connection) -> None:
    graph = _seed_snapshot(db, price=Decimal("-1"))
    with pytest.raises(DBAPIError, match="append-only"):
        with db.begin_nested():
            db.execute(
                update(TokenSnapshot)
                .where(TokenSnapshot.id == graph["snapshot_id"])
                .values(normalization_version=99)
            )
    with pytest.raises(DBAPIError, match="append-only"):
        with db.begin_nested():
            db.execute(delete(TokenSnapshot).where(TokenSnapshot.id == graph["snapshot_id"]))
    with pytest.raises(DBAPIError, match="append-only"):
        with db.begin_nested():
            db.execute(text("TRUNCATE token_snapshots CASCADE"))

    stored = db.execute(
        select(TokenSnapshot.normalization_version, TokenSnapshot.price).where(
            TokenSnapshot.id == graph["snapshot_id"]
        )
    ).one()
    assert stored.normalization_version == 1
    assert stored.price == Decimal("-1")


def test_token_primary_pairs_reject_update_and_delete(db: Connection) -> None:
    token_id = _insert_token(db)
    collection_id = uuid.uuid4()
    _insert_run(db, collection_id, "success")
    row_id = uuid.uuid4()
    db.execute(
        insert(TokenPrimaryPair).values(
            id=row_id,
            token_id=token_id,
            collection_id=collection_id,
            pair_id=None,
            pair_address=None,
            status="unresolved",
            rule="base_liquidity_v2",
            decision_reason="no_base_pair",
            liquidity_known=False,
            recorded_at=_CAPTURED_AT,
        )
    )
    with pytest.raises(DBAPIError, match="append-only"):
        with db.begin_nested():
            db.execute(
                update(TokenPrimaryPair)
                .where(TokenPrimaryPair.id == row_id)
                .values(decision_reason="changed")
            )
    with pytest.raises(DBAPIError, match="append-only"):
        with db.begin_nested():
            db.execute(delete(TokenPrimaryPair).where(TokenPrimaryPair.id == row_id))
    with pytest.raises(DBAPIError, match="append-only"):
        with db.begin_nested():
            db.execute(text("TRUNCATE token_primary_pairs"))
    stored = db.execute(
        select(TokenPrimaryPair.decision_reason, TokenPrimaryPair.liquidity_known).where(
            TokenPrimaryPair.id == row_id
        )
    ).one()
    assert stored.decision_reason == "no_base_pair"
    assert stored.liquidity_known is False


def test_required_token_address_rejects_null(db: Connection) -> None:
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.execute(insert(Token).values(id=uuid.uuid4(), chain="solana", address=None))


def test_transaction_rollback_discards_inserted_token(test_settings: Settings) -> None:
    engine = create_db_engine(test_settings.database_url)
    token_id = uuid.uuid4()
    with engine.connect() as connection:
        transaction = connection.begin()
        connection.execute(
            insert(Token).values(id=token_id, chain="solana", address=f"roll-{token_id.hex}")
        )
        transaction.rollback()
        found = connection.execute(
            select(Token.id).where(Token.id == token_id)
        ).scalar_one_or_none()
    engine.dispose()
    assert found is None


def _insert_run(connection: Connection, run_id: uuid.UUID, status: str) -> None:
    connection.execute(
        insert(CollectionRun).values(
            collection_id=run_id,
            source="dexscreener",
            started_at=_CAPTURED_AT,
            finished_at=_CAPTURED_AT,
            status=status,
            candidates=1,
            succeeded=1,
            skipped=0,
            failed=0,
            error_summary=None,
        )
    )


def _insert_token(connection: Connection, address: str | None = None) -> uuid.UUID:
    token_id = uuid.uuid4()
    connection.execute(
        insert(Token).values(
            id=token_id,
            chain="solana",
            address=address or f"mint-{token_id.hex}",
        )
    )
    return token_id


def _insert_pair(
    connection: Connection,
    base_token_id: uuid.UUID,
    quote_token_id: uuid.UUID,
    pair_address: str | None = None,
    pair_type: str = "unknown",
) -> uuid.UUID:
    pair_id = uuid.uuid4()
    connection.execute(
        insert(Pair).values(
            id=pair_id,
            chain="solana",
            pair_address=pair_address or f"pair-{pair_id.hex}",
            base_token_id=base_token_id,
            quote_token_id=quote_token_id,
            dex_id="raydium",
            pair_type=pair_type,
        )
    )
    return pair_id


def _seed_snapshot(
    connection: Connection,
    price: Decimal | None = None,
    liquidity: Decimal | None = None,
    available_at: datetime | None = None,
) -> dict[str, uuid.UUID]:
    base_id = _insert_token(connection)
    quote_id = _insert_token(connection)
    pair_id = _insert_pair(connection, base_id, quote_id)
    collection_id = uuid.uuid4()
    connection.execute(
        insert(CollectionRun).values(
            collection_id=collection_id,
            source="dexscreener",
            started_at=_CAPTURED_AT,
            finished_at=None,
            status="started",
            candidates=1,
            succeeded=0,
            skipped=0,
            failed=0,
            error_summary=None,
        )
    )
    raw_payload_id = uuid.uuid4()
    connection.execute(
        insert(RawPayload).values(
            id=raw_payload_id,
            collection_id=collection_id,
            source="dexscreener",
            endpoint="/tokens/v1/solana/{addresses}",
            request_params=None,
            fetched_at=_CAPTURED_AT,
            http_status=200,
            payload={},
            payload_hash=uuid.uuid4().hex,
        )
    )
    snapshot_id = uuid.uuid4()
    graph = {
        "token_id": base_id,
        "pair_id": pair_id,
        "collection_id": collection_id,
        "raw_payload_id": raw_payload_id,
        "snapshot_id": snapshot_id,
    }
    _insert_snapshot(connection, graph, snapshot_id=snapshot_id, price=price,
                     liquidity=liquidity, available_at=available_at)
    connection.execute(
        insert(SnapshotMetric).values(
            snapshot_id=snapshot_id,
            window="5m",
            price_change=None,
            volume=None,
            buys=None,
            sells=None,
        )
    )
    connection.execute(
        insert(TokenOutcome).values(
            id=uuid.uuid4(),
            token_id=base_id,
            evaluated_at=_CAPTURED_AT,
            horizon="24h",
            liquidity_drop_pct=None,
            price_drop_pct=None,
            label=None,
        )
    )
    return graph


def _insert_snapshot(
    connection: Connection,
    graph: dict[str, uuid.UUID],
    snapshot_id: uuid.UUID | None = None,
    price: Decimal | None = None,
    liquidity: Decimal | None = None,
    available_at: datetime | None = None,
) -> None:
    connection.execute(
        insert(TokenSnapshot).values(
            id=snapshot_id or uuid.uuid4(),
            token_id=graph["token_id"],
            pair_id=graph["pair_id"],
            collection_id=graph["collection_id"],
            captured_at=_CAPTURED_AT,
            available_at=available_at,
            source_timestamp=None,
            raw_payload_id=graph["raw_payload_id"],
            normalization_version=1,
            price=price,
            liquidity=liquidity,
        )
    )


def test_discovery_reference_report_counts_missing_and_preserves_history(db: Connection) -> None:
    import importlib.util
    from pathlib import Path

    from meme_coin_intelligence.db.models import DiscoveryReferencePoll, DiscoveryReferencePool

    path = Path(__file__).resolve().parents[2] / "scripts" / "discovery_coverage_report.py"
    spec = importlib.util.spec_from_file_location("discovery_coverage_report", path)
    assert spec is not None and spec.loader is not None
    report = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(report)

    graph = _seed_snapshot(db, available_at=_CAPTURED_AT + timedelta(seconds=180))
    observed_at = _CAPTURED_AT
    poll_id = uuid.uuid4()
    db.execute(insert(DiscoveryReferencePoll).values(
        id=poll_id, observed_at=observed_at, page=1, status="success",
        http_status=200, payload={"data": []},
    ))
    first_address = db.execute(
        select(Pair.pair_address).where(Pair.id == graph["pair_id"])
    ).scalar_one()
    for address in (first_address, "unseen-pair"):
        db.execute(insert(DiscoveryReferencePool).values(
            id=uuid.uuid4(), poll_id=poll_id, pair_address=address,
        ))
    result = report.measure(db, observed_at - timedelta(seconds=1),
                     observed_at + timedelta(hours=1))
    assert (result["reference_pairs"], result["matched_pairs"],
            result["missing_pairs"], result["within_5m_pct"]) == (2, 1, 1, 50)
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(update(DiscoveryReferencePool).where(
                DiscoveryReferencePool.poll_id == poll_id
            ).values(pair_address="altered"))
