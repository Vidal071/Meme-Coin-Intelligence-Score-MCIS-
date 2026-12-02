"""Read-only data health report."""

import importlib.util
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import insert, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from meme_coin_intelligence.core.config import Settings
from meme_coin_intelligence.db.models import (
    CollectionRun,
    DataQualityFlag,
    Pair,
    RawPayload,
    SnapshotMetric,
    Token,
    TokenPrimaryPair,
    TokenSnapshot,
)
from meme_coin_intelligence.db.session import create_db_engine

_AS_OF = datetime(2099, 6, 15, 12, 30, tzinfo=UTC)
_STARTED = _AS_OF - timedelta(minutes=30)
_REPORT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "data_health_report.py"


def _report():
    spec = importlib.util.spec_from_file_location("data_health_report", _REPORT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reason_events_count_notes_and_run_level_reasons() -> None:
    report = _report()
    notes = report.reason_events(
        "success",
        '{"notes": [{"reason": "no_pairs_returned"}, '
        '{"reason": "http_error", "addresses": ["a", "b"]}], "label": "x"}',
    )
    assert notes == [
        ("no_pairs_returned", "catatan", 1),
        ("http_error", "catatan", 2),
    ]
    assert report.reason_events(
        "skipped",
        '{"reason": "collector_lock_held", "label": "x"}',
    ) == [("collector_lock_held", "status", 1)]
    assert report.reason_events("success", None) == []
    assert report.reason_events("failed", "{") == [("unparseable_error_summary", "status", 1)]
    assert report.decision_version(
        "primary_selected", "primary_pair", {"rule_version": "v2"}
    ) == "v2"
    assert report.decision_version(
        "primary_selected", "primary_pair_v1", {"rule": "base_liquidity_v1"}
    ) == "v1_audit"
    assert report.decision_version(
        "primary_selected", "primary_pair", {"rule": "base_liquidity_v1"}
    ) == "v1"
    assert report.decision_version(
        "primary_selected", "primary_pair", {"rule": "base_liquidity_v2"}
    ) == "v2"
    assert report.decision_version("primary_pair_changed", "primary_pair", {}) is None


def test_missing_duration_and_growth_stay_null() -> None:
    report = _report()
    assert report.growth_per_day(100, None, _AS_OF) is None
    assert report.growth_per_day(100, _AS_OF, _AS_OF) is None
    rendered = report.render_report(
        report.HealthReport(
            as_of=_AS_OF,
            statuses=(
                report.StatusCount("started", 0, None, None),
                report.StatusCount("success", 0, None, None),
                report.StatusCount("partial_success", 0, None, None),
                report.StatusCount("failed", 0, None, None),
                report.StatusCount("skipped", 0, None, None),
            ),
            overall_avg_duration_seconds=None,
            overall_max_duration_seconds=None,
            reasons=(),
            last_snapshot_at=None,
            freshness_seconds=None,
            snapshots_per_hour=report.hour_buckets(_AS_OF, {}),
            unique_tokens=0,
            observed_tokens=0,
            tokens_in_multiple_runs=0,
            primary_cross=(),
            flags=(
                report.FlagCount("primary_pair_changed", None, 0),
                report.FlagCount("window_exceeds_pair_age", None, 0),
            ),
            unknown_dex_ids=(),
            tables=(),
            raw_payloads_bytes=None,
            growth_bytes_per_day=None,
            growth_span_seconds=None,
            new_tokens_per_hour=report.hour_buckets(_AS_OF, {}),
            observation_distribution=(),
            gaps=(),
            primary_changes=(),
            window_age_ratios=(),
        )
    )
    assert "umur_detik: NULL" in rendered
    assert "estimasi_pertumbuhan_bytes_per_hari: NULL" in rendered
    assert "postgresql" not in rendered
    assert rendered.count("\n") > 20
    hours = report.hour_buckets(_AS_OF, {})
    assert len(hours) == 24
    assert all(count == 0 for _, count in hours)


def test_report_reads_seeded_rows_without_writing(db: Connection) -> None:
    report = _report()
    before = report.build_report(db, _AS_OF)
    token_id, _quote_id, pair_id = _tokens_and_pair(db)
    _unknown_pair(db, token_id, _quote_id)
    first = _run(
        db,
        "success",
        timedelta(seconds=12),
        '{"notes": [{"reason": "no_pairs_returned"}]}',
        interval=Decimal("10"),
    )
    second = _run(
        db,
        "skipped",
        timedelta(0),
        '{"reason": "collector_lock_held", "label": "x"}',
        interval=Decimal("10"),
    )
    raw_id = _payload(db, first)
    _snapshot(db, token_id, pair_id, first, raw_id, _STARTED)
    _snapshot(db, token_id, pair_id, second, _payload(db, second), _STARTED + timedelta(minutes=5))
    db.execute(
        insert(DataQualityFlag).values(
            id=uuid.uuid4(),
            snapshot_id=_snapshot_id(db, first),
            field="primary_pair",
            flag_code="primary_pair_changed",
            severity="info",
            details={"previous_pair_address": "old", "pair_address": "new"},
        )
    )
    db.execute(
        insert(TokenPrimaryPair).values(
            id=uuid.uuid4(),
            token_id=token_id,
            collection_id=first,
            pair_id=pair_id,
            pair_address="pair-health",
            status="selected",
            rule="base_liquidity_v2",
            decision_reason="sole_base_pair",
            liquidity_known=True,
            recorded_at=_STARTED,
        )
    )

    after = report.build_report(db, _AS_OF)
    assert _status(after, "success").count == _status(before, "success").count + 1
    assert _status(after, "skipped").count == _status(before, "skipped").count + 1
    assert _status(before, "success").count == 0
    assert _status(after, "success").avg_duration_seconds == Decimal("12")
    assert _status(after, "success").max_duration_seconds == Decimal("12")
    assert before.overall_avg_duration_seconds is None
    assert after.overall_avg_duration_seconds == Decimal("12")
    assert after.overall_max_duration_seconds == Decimal("12")
    assert ("no_pairs_returned", "catatan", "success") in {
        (item.reason, item.origin, item.run_status) for item in after.reasons
    }
    assert ("collector_lock_held", "status", "skipped") in {
        (item.reason, item.origin, item.run_status) for item in after.reasons
    }
    assert after.unique_tokens == before.unique_tokens + 2
    assert after.observed_tokens == before.observed_tokens + 1
    assert after.tokens_in_multiple_runs == before.tokens_in_multiple_runs + 1
    assert ("bonding_curve", True, "sole_base_pair", 1) in _cross_delta(before, after)
    assert _flag(after, "primary_pair_changed") == _flag(before, "primary_pair_changed") + 1
    assert _flag(after, "window_exceeds_pair_age") == _flag(before, "window_exceeds_pair_age")
    assert _dex(after, "raydium") == _dex(before, "raydium") + 1
    hour = _STARTED.replace(minute=0, second=0, microsecond=0)
    assert dict(after.snapshots_per_hour)[hour] == dict(before.snapshots_per_hour)[hour] + 2
    assert after.raw_payloads_bytes is not None
    assert after.growth_bytes_per_day is not None
    hour = _STARTED.replace(minute=0, second=0, microsecond=0)
    assert dict(after.new_tokens_per_hour)[hour] == dict(before.new_tokens_per_hour)[hour] + 1
    observed = dict(after.observation_distribution)
    previous = dict(before.observation_distribution)
    assert observed[2] == previous.get(2, 0) + 1
    added_changes = [
        item
        for item in after.primary_changes
        if item.token_address not in {row.token_address for row in before.primary_changes}
    ]
    assert any(
        item.previous_pair_address == "old" and item.pair_address == "new" for item in added_changes
    )
    assert any(
        item.gap_seconds == Decimal("300") and item.interval_seconds == Decimal("10")
        for item in after.gaps
    )
    db.execute(
        insert(SnapshotMetric).values(
            snapshot_id=_snapshot_id(db, first),
            window="5m",
            price_change=None,
            volume=None,
            buys=None,
            sells=None,
        )
    )
    db.execute(
        insert(DataQualityFlag).values(
            id=uuid.uuid4(),
            snapshot_id=_snapshot_id(db, first),
            field="5m",
            flag_code="window_exceeds_pair_age",
            severity="info",
            details={"window": "5m"},
        )
    )
    measured = report.build_report(db, _AS_OF)
    before_ratio = _window(before, "5m")
    after_ratio = _window(measured, "5m")
    assert after_ratio.measured == (before_ratio.measured or 0) + 1
    assert after_ratio.flagged == (before_ratio.flagged or 0) + 1
    assert after_ratio.ratio == Decimal(after_ratio.flagged) / Decimal(after_ratio.measured)


def test_read_only_connection_rejects_insert(test_settings: Settings) -> None:
    report = _report()
    engine = create_db_engine(test_settings.database_url)
    try:
        with report.read_only_connection(engine) as connection:
            assert connection.scalar(text("SHOW transaction_read_only")) == "on"
            with pytest.raises(DBAPIError, match="read-only"):
                connection.execute(
                    insert(Token).values(
                        id=uuid.uuid4(),
                        chain="solana",
                        address=f"mint-{uuid.uuid4().hex}",
                    )
                )
        with engine.connect() as connection:
            assert connection.scalar(text("SHOW transaction_read_only")) == "off"
            connection.execute(
                insert(Token).values(
                    id=uuid.uuid4(),
                    chain="solana",
                    address=f"mint-{uuid.uuid4().hex}",
                )
            )
            connection.rollback()
    finally:
        engine.dispose()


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


def _tokens_and_pair(connection: Connection) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    token_id = uuid.uuid4()
    quote_id = uuid.uuid4()
    pair_id = uuid.uuid4()
    connection.execute(
        insert(Token).values(id=token_id, chain="solana", address=f"mint-{token_id.hex}")
    )
    connection.execute(
        insert(Token).values(id=quote_id, chain="solana", address=f"mint-{quote_id.hex}")
    )
    connection.execute(
        insert(Pair).values(
            id=pair_id,
            chain="solana",
            pair_address=f"pair-{pair_id.hex}",
            base_token_id=token_id,
            quote_token_id=quote_id,
            dex_id="raydium",
            pair_type="bonding_curve",
        )
    )
    return token_id, quote_id, pair_id


def _unknown_pair(connection: Connection, base_id: uuid.UUID, quote_id: uuid.UUID) -> None:
    pair_id = uuid.uuid4()
    connection.execute(
        insert(Pair).values(
            id=pair_id,
            chain="solana",
            pair_address=f"pair-{pair_id.hex}",
            base_token_id=base_id,
            quote_token_id=quote_id,
            dex_id="raydium",
            pair_type="unknown",
        )
    )


def _run(
    connection: Connection,
    status: str,
    duration: timedelta,
    summary: str,
    interval: Decimal | None = None,
) -> uuid.UUID:
    collection_id = uuid.uuid4()
    connection.execute(
        insert(CollectionRun).values(
            collection_id=collection_id,
            source="dexscreener",
            started_at=_STARTED,
            finished_at=_STARTED + duration,
            status=status,
            candidates=1,
            succeeded=1 if status == "success" else 0,
            skipped=0,
            failed=0,
            error_summary=summary,
            collector_interval_seconds=interval,
            config_version="1" if interval is not None else None,
        )
    )
    return collection_id


def _payload(connection: Connection, collection_id: uuid.UUID) -> uuid.UUID:
    raw_id = uuid.uuid4()
    connection.execute(
        insert(RawPayload).values(
            id=raw_id,
            collection_id=collection_id,
            source="dexscreener",
            endpoint="/tokens/v1/solana/batch",
            request_params={"collection": str(collection_id)},
            fetched_at=_STARTED,
            http_status=200,
            payload={"ok": True},
            payload_hash=uuid.uuid4().hex,
        )
    )
    return raw_id


def _snapshot(
    connection: Connection,
    token_id: uuid.UUID,
    pair_id: uuid.UUID,
    collection_id: uuid.UUID,
    raw_id: uuid.UUID,
    captured_at: datetime,
) -> None:
    connection.execute(
        insert(TokenSnapshot).values(
            id=uuid.uuid4(),
            token_id=token_id,
            pair_id=pair_id,
            collection_id=collection_id,
            captured_at=captured_at,
            source_timestamp=None,
            raw_payload_id=raw_id,
            normalization_version=1,
            price=Decimal("1"),
            liquidity=Decimal("4"),
        )
    )


def _snapshot_id(connection: Connection, collection_id: uuid.UUID) -> uuid.UUID:
    return connection.execute(
        text("SELECT id FROM token_snapshots WHERE collection_id = :collection_id"),
        {"collection_id": collection_id},
    ).scalar_one()


def _window(report, window: str):
    return next(item for item in report.window_age_ratios if item.window == window)


def _status(report, status: str):
    return next(item for item in report.statuses if item.status == status)


def _flag(report, code: str) -> int:
    return sum(item.count for item in report.flags if item.flag_code == code)


def _dex(report, dex_id: str) -> int:
    return dict(report.unknown_dex_ids).get(dex_id, 0)


def _cross_delta(before, after) -> set[tuple]:
    previous = {
        (pair_type, known, reason): count
        for pair_type, known, reason, count in before.primary_cross
    }
    current = {
        (pair_type, known, reason): count
        for pair_type, known, reason, count in after.primary_cross
    }
    delta = []
    for key, count in current.items():
        delta.append((*key, count - previous.get(key, 0)))
    return set(delta)
