"""APScheduler process for the DEX Screener collector.

The first tick waits one full interval. Overlapping ticks in this process are
refused by max_instances and recorded. A signal sets the stop event before the
scheduler waits for the running tick to close its collection run.
"""

import signal
import threading
from datetime import UTC, datetime, timedelta

from apscheduler.events import EVENT_JOB_MAX_INSTANCES
from apscheduler.schedulers.base import STATE_STOPPED
from apscheduler.schedulers.blocking import BlockingScheduler
from sqlalchemy.engine import Engine

from meme_coin_intelligence.analytics.evaluations import persist_evaluations
from meme_coin_intelligence.core.config import Settings, get_settings
from meme_coin_intelligence.core.logging import configure_logging, get_logger
from meme_coin_intelligence.worker.discovery_reference import collect_reference
from meme_coin_intelligence.worker.jobs import (
    engine_from_settings,
    record_job_overlap,
    run_collector_tick,
)

COLLECTOR_JOB_ID = "dexscreener_collector"
logger = get_logger("worker.scheduler")


def collector_job_options(interval_seconds: float) -> dict[str, object]:
    return {
        "seconds": interval_seconds,
        "max_instances": 1,
        "coalesce": True,
        "misfire_grace_time": max(1, int(interval_seconds)),
    }


def signal_shutdown(stop: threading.Event, scheduler: BlockingScheduler) -> None:
    stop.set()
    if scheduler.state == STATE_STOPPED:
        return
    scheduler.shutdown(wait=True)


def collect_and_evaluate(engine: Engine, settings: Settings, *, stop: threading.Event) -> None:
    tick = run_collector_tick(engine, settings, stop=stop)
    if tick.outcome not in {"success", "partial_success"} or tick.collection_id is None:
        return
    result = persist_evaluations(
        engine,
        max_age_seconds=settings.snapshot_max_age_seconds,
        limit=500,
        collection_id=tick.collection_id,
    )
    logger.info("MCIS evaluations saved: %d (collection %s)", result["count"], tick.collection_id)


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    engine = engine_from_settings(settings)
    stop = threading.Event()
    scheduler = BlockingScheduler(timezone="UTC")
    options = collector_job_options(settings.collector_interval_seconds)
    first_run = datetime.now(UTC) + timedelta(seconds=settings.collector_interval_seconds)
    scheduler.add_job(
        lambda: collect_and_evaluate(engine, settings, stop=stop),
        trigger="interval",
        id=COLLECTOR_JOB_ID,
        next_run_time=first_run,
        replace_existing=True,
        **options,
    )
    if settings.discovery_reference_enabled:
        scheduler.add_job(
            lambda: collect_reference(engine, settings),
            trigger="interval",
            id="geckoterminal_new_pools_reference",
            next_run_time=first_run,
            replace_existing=True,
            **options,
        )
    scheduler.add_listener(
        lambda event: record_job_overlap(engine, settings=settings),
        EVENT_JOB_MAX_INSTANCES,
    )
    _install_signals(stop, scheduler)
    logger.info("collector worker started")
    try:
        scheduler.start()
    finally:
        engine.dispose()


def _install_signals(stop: threading.Event, scheduler: BlockingScheduler) -> None:
    def handler(_signum: int, _frame: object) -> None:
        signal_shutdown(stop, scheduler)

    signal.signal(signal.SIGINT, handler)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handler)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, handler)
