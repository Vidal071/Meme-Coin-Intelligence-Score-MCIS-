"""Collector lock, shutdown, and the admin operations report."""

import asyncio
import io
import json
import logging
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.solana_keys import address_for

from meme_coin_intelligence.api.app import create_app
from meme_coin_intelligence.collectors.source import FetchResult
from meme_coin_intelligence.core.config import Settings
from meme_coin_intelligence.core.logging import _ContextFilter, _JsonFormatter
from meme_coin_intelligence.db.models import (
    CollectionRun,
    DataQualityFlag,
    Pair,
    RawPayload,
    Token,
    TokenSnapshot,
)
from meme_coin_intelligence.db.session import create_db_engine
from meme_coin_intelligence.services.collector_report import build_collector_report
from meme_coin_intelligence.worker.jobs import record_job_overlap, run_collector_tick
from meme_coin_intelligence.worker.lock import CollectorLock
from meme_coin_intelligence.worker.scheduler import collector_job_options, signal_shutdown


def test_collector_interval_starts_conservative(test_settings: Settings) -> None:
    assert Settings.model_fields["collector_interval_seconds"].default == 300
    settings = Settings(
        database_url=test_settings.database_url,
        env="test",
        collector_interval_seconds=300,
    )
    options = collector_job_options(settings.collector_interval_seconds)
    assert options["seconds"] == 300
    assert options["max_instances"] == 1
    assert options["coalesce"] is True


def test_signal_shutdown_stops_the_running_tick() -> None:
    stop = threading.Event()

    class Scheduler:
        def __init__(self) -> None:
            self.state = 1
            self.wait: bool | None = None

        def shutdown(self, wait: bool = True) -> None:
            self.wait = wait
            self.state = 0

    scheduler = Scheduler()
    signal_shutdown(stop, scheduler)  # type: ignore[arg-type]
    assert stop.is_set()
    assert scheduler.wait is True


def test_two_workers_record_one_skipped_run(test_settings: Settings) -> None:
    release = threading.Event()
    started = threading.Event()
    settings = _settings(test_settings)
    engine = create_db_engine(settings.database_url)
    source = _HoldingSource(started, release)
    results: list = []

    def run() -> None:
        results.append(
            run_collector_tick(engine, settings, stop=threading.Event(), source=source)
        )

    threads = [threading.Thread(target=run), threading.Thread(target=run)]
    try:
        for thread in threads:
            thread.start()
        assert started.wait(5)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if any(item.outcome == "skipped" for item in results):
                break
            time.sleep(0.02)
        release.set()
        for thread in threads:
            thread.join(5)
        assert sorted(item.outcome for item in results) == ["skipped", "success"]
        skipped = next(item for item in results if item.outcome == "skipped")
        with Session(engine) as session:
            run_row = session.get(CollectionRun, skipped.collection_id)
            assert run_row is not None
            assert run_row.status == "skipped"
            assert json.loads(run_row.error_summary or "")["reason"] == "collector_lock_held"
    finally:
        release.set()
        for thread in threads:
            thread.join(5)
        engine.dispose()


def test_shutdown_during_a_run_marks_partial(test_settings: Settings) -> None:
    stop = threading.Event()
    entered = threading.Event()
    settings = _settings(test_settings, dexscreener_token_batch_size=1)
    engine = create_db_engine(settings.database_url)
    source = _BatchSource(
        [address_for(uuid.uuid4().int), address_for(uuid.uuid4().int)],
        entered,
        stop,
    )
    result: dict = {}

    def run() -> None:
        result["tick"] = run_collector_tick(engine, settings, stop=stop, source=source)

    thread = threading.Thread(target=run)
    try:
        thread.start()
        assert entered.wait(5)
        stop.set()
        thread.join(5)
        tick = result["tick"]
        assert tick.outcome == "partial_success"
        with Session(engine) as session:
            run_row = session.get(CollectionRun, tick.collection_id)
            assert run_row is not None
            assert run_row.status == "partial_success"
            assert run_row.succeeded == 1
            assert run_row.failed == 1
            assert _has_reason(run_row.error_summary, "shutdown")
    finally:
        stop.set()
        thread.join(5)
        engine.dispose()


def test_shutdown_before_work_marks_failed(test_settings: Settings) -> None:
    stop = threading.Event()
    stop.set()
    settings = _settings(test_settings)
    engine = create_db_engine(settings.database_url)
    try:
        tick = run_collector_tick(engine, settings, stop=stop, source=_ClosedSource())
        with Session(engine) as session:
            run_row = session.get(CollectionRun, tick.collection_id)
            assert run_row is not None
            assert run_row.status == "failed"
            assert run_row.succeeded == 0
            assert _has_reason(run_row.error_summary, "shutdown")
            assert run_row.collector_interval_seconds == Decimal(
                str(settings.collector_interval_seconds)
            )
            assert run_row.config_version == settings.collector_config_version
    finally:
        engine.dispose()


def test_scheduler_overlap_is_recorded(test_settings: Settings) -> None:
    moment = datetime.now(UTC) + timedelta(days=40000, seconds=uuid.uuid4().int % 100000)
    settings = _settings(
        test_settings,
        collector_interval_seconds=240,
        collector_config_version="overlap-1",
    )
    engine = create_db_engine(test_settings.database_url)
    try:
        record_job_overlap(engine, clock=lambda: moment, settings=settings)
        with Session(engine) as session:
            rows = list(
                session.scalars(select(CollectionRun).where(CollectionRun.started_at == moment))
            )
        assert len(rows) == 1
        assert rows[0].status == "skipped"
        assert json.loads(rows[0].error_summary or "")["reason"] == "job_overlap"
        assert rows[0].collector_interval_seconds == Decimal("240")
        assert rows[0].config_version == "overlap-1"
    finally:
        engine.dispose()


def test_lock_skip_log_names_the_recorded_collection(test_settings: Settings) -> None:
    settings = _settings(
        test_settings,
        collector_interval_seconds=120,
        collector_config_version="lock-1",
    )
    engine = create_db_engine(settings.database_url)
    lock = CollectorLock(engine)
    assert lock.try_acquire()
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(_ContextFilter())
    handler.setFormatter(_JsonFormatter())
    logger = logging.getLogger("meme_coin_intelligence.worker.collector")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        tick = run_collector_tick(
            engine,
            settings,
            stop=threading.Event(),
            source=_ClosedSource(),
        )
        payload = json.loads(stream.getvalue())
        assert payload["collection_id"] == str(tick.collection_id)
        with Session(engine) as session:
            row = session.get(CollectionRun, tick.collection_id)
            assert row is not None
            assert row.status == "skipped"
            assert row.started_at == row.finished_at
            assert row.collector_interval_seconds == Decimal("120")
            assert row.config_version == "lock-1"
    finally:
        logger.removeHandler(handler)
        lock.release()
        engine.dispose()


def test_collector_lock_is_held_until_transaction_ends(test_settings: Settings) -> None:
    engine = create_db_engine(test_settings.database_url)
    first = CollectorLock(engine)
    second = CollectorLock(engine)
    try:
        assert first.try_acquire()
        assert not second.try_acquire()
        first.release()
        assert second.try_acquire()
    finally:
        first.release()
        second.release()
        engine.dispose()


def test_failed_attempt_keeps_its_start_time(test_settings: Settings) -> None:
    started = datetime(2099, 3, 1, tzinfo=UTC)
    finished = started + timedelta(seconds=9)
    moments = iter((started, started, finished))
    settings = _settings(
        test_settings,
        collector_interval_seconds=180,
        collector_config_version="fail-1",
    )
    engine = create_db_engine(settings.database_url)
    try:
        tick = run_collector_tick(
            engine,
            settings,
            stop=threading.Event(),
            source=_BrokenSource(),
            clock=lambda: next(moments),
        )
        assert tick.outcome == "failed"
        with Session(engine) as session:
            row = session.get(CollectionRun, tick.collection_id)
            assert row is not None
            assert row.started_at == started
            assert row.finished_at == finished
            assert row.collector_interval_seconds == Decimal("180")
            assert row.config_version == "fail-1"
            assert "secret-boom" not in (row.error_summary or "")
            assert json.loads(row.error_summary or "")["error_type"] == "RuntimeError"
    finally:
        engine.dispose()


def test_worker_compose_restarts_unless_stopped_and_checks_health() -> None:
    compose = Path(__file__).resolve().parents[2].joinpath("infra", "docker-compose.yml").read_text(
        encoding="utf-8"
    )
    worker = compose.split("\n  worker:\n", 1)[1].split("\nvolumes:\n", 1)[0]
    assert "restart: unless-stopped" in worker
    assert "healthcheck:" in worker
    assert "os.kill(1, 0)" in worker


def test_collector_report_keeps_null_rates_distinct_from_zero(test_settings: Settings) -> None:
    captured = _later_than_history(test_settings)
    engine = create_db_engine(test_settings.database_url)
    try:
        with Session(engine) as session:
            collection_id = _seed_measured_run(session, captured)
            session.commit()
            report = build_collector_report(
                session,
                now=captured + timedelta(seconds=120),
                limit=1,
            )
            empty = build_collector_report(session, now=captured, limit=0)
        assert report["runs"][0]["collection_id"] == str(collection_id)
        assert report["runs"][0]["duration_seconds"] == 5
        assert report["freshness"]["age_seconds"] == 120
        assert report["null_rate"] == 0.5
        assert report["duplicate_rate"] == 0.5
        assert report["unresolved_pair_rate"] == 0.5
        assert empty["runs"] == []
        assert empty["null_rate"] is None
        assert empty["duplicate_rate"] is None
        assert empty["unresolved_pair_rate"] is None
    finally:
        engine.dispose()


async def test_operations_endpoint_requires_the_admin_key(test_settings: Settings) -> None:
    captured = _later_than_history(test_settings)
    engine = create_db_engine(test_settings.database_url)
    try:
        with Session(engine) as session:
            collection_id = _seed_measured_run(session, captured)
            session.commit()
    finally:
        engine.dispose()
    settings = _settings(test_settings, admin_api_key="ops-test-key", operations_run_limit=1)
    app = create_app(settings)
    closed = create_app(_settings(test_settings, admin_api_key=""))
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            missing = await client.get("/api/v1/operations/collector")
            wrong = await client.get(
                "/api/v1/operations/collector",
                headers={"X-Admin-Key": "not-the-key"},
            )
            accepted = await client.get(
                "/api/v1/operations/collector",
                headers={"X-Admin-Key": "ops-test-key"},
            )
        async with AsyncClient(
            transport=ASGITransport(app=closed),
            base_url="http://test",
        ) as closed_client:
            blank = await closed_client.get(
                "/api/v1/operations/collector",
                headers={"X-Admin-Key": "ops-test-key"},
            )
    finally:
        app.state.engine.dispose()
        closed.state.engine.dispose()

    assert missing.status_code == 401
    assert wrong.status_code == 401
    assert blank.status_code == 401
    assert "ops-test-key" not in missing.text
    assert "not-the-key" not in wrong.text
    assert accepted.status_code == 200
    body = accepted.json()
    assert body["runs"][0]["collection_id"] == str(collection_id)
    assert body["runs"][0]["status"] == "success"
    assert body["null_rate"] == 0.5
    assert body["duplicate_rate"] == 0.5
    assert body["unresolved_pair_rate"] == 0.5
    assert body["freshness"]["last_snapshot_at"] is not None
    assert body["runs"][0]["duration_seconds"] == 5


class _HoldingSource:
    def __init__(self, started: threading.Event, release: threading.Event) -> None:
        self._started = started
        self._release = release

    async def fetch_latest_token_profiles(self) -> FetchResult:
        self._started.set()
        while not self._release.is_set():
            await asyncio_sleep()
        return _fetch("/token-profiles/latest/v1", [], {"kind": "profiles"})

    async def fetch_token_pairs(self, chain_id: str, token_addresses: list[str]) -> FetchResult:
        return _fetch("/tokens/v1/solana/batch", [], {"chain": chain_id})


class _BatchSource:
    def __init__(
        self,
        addresses: list[str],
        entered: threading.Event,
        stop: threading.Event,
    ) -> None:
        self._addresses = addresses
        self._entered = entered
        self._stop = stop
        self.pair_calls = 0

    async def fetch_latest_token_profiles(self) -> FetchResult:
        parsed = [
            {"chainId": "solana", "tokenAddress": address} for address in self._addresses
        ]
        return _fetch("/token-profiles/latest/v1", parsed, {"kind": "profiles"})

    async def fetch_token_pairs(self, chain_id: str, token_addresses: list[str]) -> FetchResult:
        self.pair_calls += 1
        if self.pair_calls == 1:
            self._entered.set()
            while not self._stop.is_set():
                await asyncio_sleep()
        token = token_addresses[0]
        return _fetch(
            "/tokens/v1/solana/batch",
            [
                {
                    "chainId": "solana",
                    "dexId": "raydium",
                    "pairAddress": address_for(uuid.uuid4().int),
                    "baseToken": {"address": token},
                    "quoteToken": {"address": address_for(uuid.uuid4().int)},
                    "priceUsd": "1",
                    "liquidity": {"usd": 1},
                }
            ],
            {"chain": chain_id, "addresses": list(token_addresses)},
        )


class _BrokenSource:
    async def fetch_latest_token_profiles(self) -> FetchResult:
        raise RuntimeError("secret-boom")

    async def fetch_token_pairs(self, chain_id: str, token_addresses: list[str]) -> FetchResult:
        raise AssertionError("pairs are not fetched")


class _ClosedSource:
    async def fetch_latest_token_profiles(self) -> FetchResult:
        raise AssertionError("profile fetch runs after shutdown")

    async def fetch_token_pairs(self, chain_id: str, token_addresses: list[str]) -> FetchResult:
        raise AssertionError("pair fetch runs after shutdown")


def _later_than_history(test_settings: Settings) -> datetime:
    engine = create_db_engine(test_settings.database_url)
    try:
        with Session(engine) as session:
            latest_run = session.scalar(select(func.max(CollectionRun.started_at)))
            latest_snapshot = session.scalar(select(func.max(TokenSnapshot.captured_at)))
    finally:
        engine.dispose()
    moments = [datetime.now(UTC)]
    for moment in (latest_run, latest_snapshot):
        if moment is None:
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        moments.append(moment)
    return max(moments) + timedelta(days=1)


def _settings(test_settings: Settings, **overrides: object) -> Settings:
    values: dict = {"database_url": test_settings.database_url, "env": "test"}
    values.update(overrides)
    return Settings(**values)


def _fetch(endpoint: str, parsed: list, params: dict) -> FetchResult:
    return FetchResult(
        endpoint=endpoint,
        request_params=params,
        http_status=200,
        raw_body=b"[]",
        parsed=parsed,
        parse_error=None,
        transport_error=None,
    )


async def asyncio_sleep() -> None:
    await asyncio.sleep(0.01)


def _has_reason(summary: str | None, reason: str) -> bool:
    document = json.loads(summary or "")
    return any(note.get("reason") == reason for note in document.get("notes", []))


def _seed_measured_run(session: Session, captured: datetime) -> uuid.UUID:
    collection_id = uuid.uuid4()
    base_id = uuid.uuid4()
    other_id = uuid.uuid4()
    quote_id = uuid.uuid4()
    pair_one = uuid.uuid4()
    pair_two = uuid.uuid4()
    raw_one = uuid.uuid4()
    raw_two = uuid.uuid4()
    snapshot_one = uuid.uuid4()
    snapshot_two = uuid.uuid4()
    digest = (uuid.uuid4().hex + uuid.uuid4().hex)[:64]
    session.add(
        CollectionRun(
            collection_id=collection_id,
            source="dexscreener",
            started_at=captured,
            finished_at=captured + timedelta(seconds=5),
            status="success",
            candidates=2,
            succeeded=2,
            skipped=0,
            failed=0,
        )
    )
    session.add(Token(id=base_id, chain="solana", address=address_for(uuid.uuid4().int)))
    session.add(Token(id=other_id, chain="solana", address=address_for(uuid.uuid4().int)))
    session.add(Token(id=quote_id, chain="solana", address=address_for(uuid.uuid4().int)))
    session.flush()
    session.add(
        Pair(
            id=pair_one,
            chain="solana",
            pair_address=address_for(uuid.uuid4().int),
            base_token_id=base_id,
            quote_token_id=quote_id,
            dex_id="raydium",
        )
    )
    session.add(
        Pair(
            id=pair_two,
            chain="solana",
            pair_address=address_for(uuid.uuid4().int),
            base_token_id=other_id,
            quote_token_id=quote_id,
            dex_id="raydium",
        )
    )
    session.flush()
    session.add(_payload(raw_one, collection_id, captured, digest, {"part": 1}))
    later = captured + timedelta(seconds=1)
    session.add(_payload(raw_two, collection_id, later, digest, {"part": 2}))
    session.flush()
    session.add(
        _snapshot(
            snapshot_one,
            base_id,
            pair_one,
            collection_id,
            raw_one,
            captured,
            None,
            Decimal("1"),
        )
    )
    session.add(
        _snapshot(
            snapshot_two,
            other_id,
            pair_two,
            collection_id,
            raw_two,
            captured,
            Decimal("1"),
            None,
        )
    )
    session.flush()
    session.add(_flag(snapshot_one, "primary_unresolved"))
    session.add(_flag(snapshot_two, "primary_selected"))
    session.flush()
    return collection_id


def _payload(
    raw_id: uuid.UUID,
    collection_id: uuid.UUID,
    fetched_at: datetime,
    digest: str,
    params: dict,
) -> RawPayload:
    return RawPayload(
        id=raw_id,
        collection_id=collection_id,
        source="dexscreener",
        endpoint="/tokens/v1/solana/batch",
        request_params=params,
        fetched_at=fetched_at,
        http_status=200,
        payload=[],
        payload_hash=digest,
    )


def _snapshot(
    snapshot_id: uuid.UUID,
    token_id: uuid.UUID,
    pair_id: uuid.UUID,
    collection_id: uuid.UUID,
    raw_id: uuid.UUID,
    captured: datetime,
    price: Decimal | None,
    liquidity: Decimal | None,
) -> TokenSnapshot:
    return TokenSnapshot(
        id=snapshot_id,
        token_id=token_id,
        pair_id=pair_id,
        collection_id=collection_id,
        captured_at=captured,
        raw_payload_id=raw_id,
        normalization_version=1,
        price=price,
        liquidity=liquidity,
    )


def _flag(snapshot_id: uuid.UUID, code: str) -> DataQualityFlag:
    return DataQualityFlag(
        id=uuid.uuid4(),
        snapshot_id=snapshot_id,
        field="primary_pair",
        flag_code=code,
        severity="info",
        details={"reason": "test"},
    )



def test_worker_evaluates_only_collections_that_saved_data(monkeypatch, test_settings):
    from meme_coin_intelligence.worker import scheduler
    from meme_coin_intelligence.worker.jobs import TickResult

    run_id = uuid.uuid4()
    calls = []
    monkeypatch.setattr(scheduler, "persist_evaluations", lambda *a, **kw: (
        calls.append(kw) or {"count": 1}
    ))
    for outcome in ("failed", "skipped", "success", "partial_success"):
        monkeypatch.setattr(
            scheduler, "run_collector_tick", lambda *a, status=outcome, **kw: (
                TickResult(status, run_id)
            )
        )
        scheduler.collect_and_evaluate(None, test_settings, stop=threading.Event())

    assert [call["collection_id"] for call in calls] == [run_id, run_id]
