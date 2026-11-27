"""One collector tick: take the lock, collect, or record that the tick was skipped."""

import asyncio
import json
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from meme_coin_intelligence.collectors.dexscreener import DexScreenerClient, DexScreenerConfig
from meme_coin_intelligence.collectors.geckoterminal import (
    GeckoTerminalClient,
    GeckoTerminalConfig,
)
from meme_coin_intelligence.collectors.helius import HeliusClient, HeliusConfig
from meme_coin_intelligence.collectors.labels import (
    DEXSCREENER_OBSERVATION_LABEL,
    DEXSCREENER_SOURCE,
)
from meme_coin_intelligence.collectors.pipeline import collect_observed_profiles
from meme_coin_intelligence.collectors.rugcheck import RugCheckClient, RugCheckConfig
from meme_coin_intelligence.collectors.source import MarketDataSource
from meme_coin_intelligence.core.config import Settings, get_settings
from meme_coin_intelligence.core.logging import get_logger, reset_collection_id, set_collection_id
from meme_coin_intelligence.db.models import CollectionRun
from meme_coin_intelligence.db.session import create_db_engine
from meme_coin_intelligence.repositories.collection_store import SqlCollectionStore
from meme_coin_intelligence.worker.lock import CollectorLock

logger = get_logger("worker.collector")


@dataclass(frozen=True)
class TickResult:
    outcome: str
    collection_id: uuid.UUID


def run_collector_tick(
    engine: Engine,
    settings: Settings,
    *,
    stop: threading.Event,
    source: MarketDataSource | None = None,
    clock: Callable[[], datetime] | None = None,
) -> TickResult:
    now = clock or (lambda: datetime.now(UTC))
    lock = CollectorLock(engine)
    if not lock.try_acquire():
        moment = now()
        with Session(engine) as session:
            collection_id = record_skipped_run(
                session,
                moment=moment,
                reason="collector_lock_held",
                collector_interval_seconds=settings.collector_interval_seconds,
                config_version=settings.collector_config_version,
            )
            session.commit()
        token = set_collection_id(str(collection_id))
        try:
            logger.info("collector job skipped: collector_lock_held")
        finally:
            reset_collection_id(token)
        return TickResult("skipped", collection_id)
    try:
        return _run_holding_lock(engine, settings, stop=stop, source=source, clock=now)
    finally:
        lock.release()


def record_skipped_run(
    session: Session,
    *,
    moment: datetime,
    reason: str,
    collector_interval_seconds: float,
    config_version: str,
) -> uuid.UUID:
    collection_id = uuid.uuid4()
    session.add(
        CollectionRun(
            collection_id=collection_id,
            source=DEXSCREENER_SOURCE,
            started_at=moment,
            finished_at=moment,
            status="skipped",
            candidates=0,
            succeeded=0,
            skipped=0,
            failed=0,
            error_summary=json.dumps(
                {"reason": reason, "label": DEXSCREENER_OBSERVATION_LABEL}
            ),
            collector_interval_seconds=Decimal(str(collector_interval_seconds)),
            config_version=config_version,
        )
    )
    session.flush()
    return collection_id


def _record_failed_run(
    session: Session,
    *,
    started_at: datetime,
    finished_at: datetime,
    error_type: str,
    collector_interval_seconds: float,
    config_version: str,
) -> uuid.UUID:
    collection_id = uuid.uuid4()
    session.add(
        CollectionRun(
            collection_id=collection_id,
            source=DEXSCREENER_SOURCE,
            started_at=started_at,
            finished_at=finished_at,
            status="failed",
            candidates=0,
            succeeded=0,
            skipped=0,
            failed=1,
            error_summary=json.dumps(
                {
                    "reason": "collector_error",
                    "error_type": error_type,
                    "label": DEXSCREENER_OBSERVATION_LABEL,
                }
            ),
            collector_interval_seconds=Decimal(str(collector_interval_seconds)),
            config_version=config_version,
        )
    )
    session.flush()
    return collection_id


def record_job_overlap(
    engine: Engine,
    *,
    clock: Callable[[], datetime] | None = None,
    settings: Settings | None = None,
) -> None:
    now = clock or (lambda: datetime.now(UTC))
    active = settings if settings is not None else get_settings()
    try:
        with Session(engine) as session:
            record_skipped_run(
                session,
                moment=now(),
                reason="job_overlap",
                collector_interval_seconds=active.collector_interval_seconds,
                config_version=active.collector_config_version,
            )
            session.commit()
    except Exception as exc:
        logger.error("overlap record failed", extra={"error_type": type(exc).__name__})
        return
    logger.info("collector job skipped: job_overlap")


def _run_holding_lock(
    engine: Engine,
    settings: Settings,
    *,
    stop: threading.Event,
    source: MarketDataSource | None,
    clock: Callable[[], datetime],
) -> TickResult:
    attempt_started = clock()
    with Session(engine) as session:
        store = SqlCollectionStore(
            session,
            pair_types=settings.pair_type_by_dex_id,
            common_quotes=settings.common_quote_addresses,
            collector_interval_seconds=settings.collector_interval_seconds,
            config_version=settings.collector_config_version,
        )
        try:
            summary = asyncio.run(
                _collect(settings, store, stop=stop, clock=clock, source=source)
            )
            session.commit()
        except Exception as exc:
            session.rollback()
            collection_id = _record_failed_run(
                session,
                started_at=attempt_started,
                finished_at=clock(),
                error_type=type(exc).__name__,
                collector_interval_seconds=settings.collector_interval_seconds,
                config_version=settings.collector_config_version,
            )
            session.commit()
            logger.error("collector job failed", extra={"error_type": type(exc).__name__})
            return TickResult("failed", collection_id)
    return TickResult(summary.status, summary.collection_id)


async def _collect(
    settings: Settings,
    store: SqlCollectionStore,
    *,
    stop: threading.Event,
    clock: Callable[[], datetime],
    source: MarketDataSource | None,
):
    owns_client = source is None
    client = source or DexScreenerClient(DexScreenerConfig.from_settings(settings))
    security_client = (
        RugCheckClient(RugCheckConfig.from_settings(settings))
        if settings.rugcheck_scan_enabled and settings.rugcheck_max_tokens_per_run > 0
        else None
    )
    holder_client = (
        HeliusClient(HeliusConfig.from_settings(settings))
        if settings.helius_scan_enabled
        and settings.helius_api_key
        and settings.helius_max_tokens_per_run > 0
        else None
    )
    candle_client = (
        GeckoTerminalClient(GeckoTerminalConfig.from_settings(settings))
        if settings.geckoterminal_scan_enabled
        and settings.geckoterminal_max_tokens_per_run > 0
        else None
    )
    if settings.helius_scan_enabled and not settings.helius_api_key:
        logger.warning("helius holder scan skipped: API key is not configured")
    try:
        return await collect_observed_profiles(
            client,
            store,
            batch_size=min(
                settings.collector_batch_size,
                settings.dexscreener_token_batch_size,
            ),
            clock=clock,
            should_stop=stop.is_set,
            security_source=security_client,
            security_limit=settings.rugcheck_max_tokens_per_run,
            holder_source=holder_client,
            holder_limit=settings.helius_max_tokens_per_run,
            holder_max_pages=settings.helius_max_token_accounts_pages,
            authority_source=holder_client,
            authority_limit=settings.helius_max_tokens_per_run,
            candle_source=candle_client,
            candle_limit=settings.geckoterminal_max_tokens_per_run,
        )
    finally:
        if owns_client:
            await client.aclose()
        if security_client is not None:
            await security_client.aclose()
        if holder_client is not None:
            await holder_client.aclose()
        if candle_client is not None:
            await candle_client.aclose()


def engine_from_settings(settings: Settings) -> Engine:
    return create_db_engine(settings.database_url)
