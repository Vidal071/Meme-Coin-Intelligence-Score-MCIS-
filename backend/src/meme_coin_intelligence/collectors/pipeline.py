"""Collect observed DEX Screener profiles and their pairs."""

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from meme_coin_intelligence.collectors.batching import chunk_addresses
from meme_coin_intelligence.collectors.labels import (
    DEXSCREENER_OBSERVATION_LABEL,
    RUGCHECK_SOURCE,
)
from meme_coin_intelligence.collectors.normalize import PairObservation, normalize_pairs
from meme_coin_intelligence.collectors.profiles import classify_profiles
from meme_coin_intelligence.collectors.rugcheck import RugCheckClient
from meme_coin_intelligence.collectors.source import FetchResult, MarketDataSource
from meme_coin_intelligence.core.logging import (
    get_logger,
    reset_collection_id,
    set_collection_id,
)
from meme_coin_intelligence.quality.observation import NormalizedPair, WindowObservation
from meme_coin_intelligence.quality.primary import resolve_primary, resolve_primary_v2
from meme_coin_intelligence.repositories.collection_store import CollectionStore

logger = get_logger("collectors.dexscreener")


@dataclass(frozen=True)
class CollectionSummary:
    collection_id: uuid.UUID
    status: str
    candidates: int
    succeeded: int
    skipped: int
    failed: int
    label: str
    security_candidates: int = 0
    security_succeeded: int = 0
    security_failed: int = 0


async def collect_observed_profiles(
    source: MarketDataSource,
    store: CollectionStore,
    *,
    batch_size: int,
    collection_id: uuid.UUID | None = None,
    clock: Callable[[], datetime] | None = None,
    should_stop: Callable[[], bool] | None = None,
    security_source: RugCheckClient | None = None,
    security_limit: int = 0,
) -> CollectionSummary:
    """Record tokens observed on the DEX Screener profile feed, then their pairs."""
    now = clock or (lambda: datetime.now(UTC))
    run_id = collection_id or uuid.uuid4()
    token = set_collection_id(str(run_id))
    try:
        started = now()
        store.begin_run(run_id, started)
        if _requested(should_stop):
            return _close(
                store,
                run_id,
                now(),
                candidates=0,
                succeeded=0,
                skipped=0,
                failed=1,
                notes=[{"reason": "shutdown"}],
            )
        profiles = await source.fetch_latest_token_profiles()
        store.save_response(run_id, profiles, now())
        if profiles.transport_error or profiles.parse_error or _failed_status(profiles):
            reason = profiles.transport_error or profiles.parse_error or "http_error"
            summary = _close(
                store,
                run_id,
                now(),
                candidates=0,
                succeeded=0,
                skipped=0,
                failed=1,
                notes=[{"reason": reason}],
            )
            return summary
        if _requested(should_stop):
            return _close(
                store,
                run_id,
                now(),
                candidates=0,
                succeeded=0,
                skipped=0,
                failed=1,
                notes=[{"reason": "shutdown"}],
            )
        decisions = classify_profiles(profiles.parsed)
        kept = [item.token_address for item in decisions if item.keep and item.token_address]
        skipped_profiles = [item for item in decisions if not item.keep]
        skipped = len(skipped_profiles)
        failed_notes: list[dict[str, Any]] = []
        skip_notes: list[dict[str, Any]] = []
        succeeded = 0
        failed = 0
        processed = 0
        shutdown = False
        for batch in chunk_addresses(kept, batch_size):
            if _requested(should_stop):
                failed += len(kept) - processed
                shutdown = True
                break
            fetched = await source.fetch_token_pairs("solana", batch)
            stored = store.save_response(run_id, fetched, now())
            processed += len(batch)
            if fetched.transport_error or fetched.parse_error or _failed_status(fetched):
                failed += len(batch)
                failed_notes.append(
                    {
                        "reason": fetched.transport_error or fetched.parse_error or "http_error",
                        "addresses": batch,
                    }
                )
                continue
            for address in batch:
                observations = normalize_pairs(fetched.parsed, address)
                if not observations:
                    skipped += 1
                    skip_notes.append(
                        {
                            "chain_id": "solana",
                            "token_address": address,
                            "reason": "no_pairs_returned",
                        }
                    )
                    continue
                saved = [
                    observation
                    for observation in observations
                    if store.save_pair(run_id, stored.raw_payload_id, observation, now())
                ]
                succeeded += 1
                if saved:
                    normalized = [_normalized(item) for item in saved]
                    store.record_primary_decision(
                        run_id, saved, resolve_primary_v2(address, normalized)
                    )
                    store.record_primary_decision(
                        run_id,
                        saved,
                        resolve_primary(address, normalized),
                        field="primary_pair_v1",
                    )
            if _requested(should_stop):
                failed += len(kept) - processed
                shutdown = True
                break
        notes = [
            {
                "chain_id": item.chain_id,
                "token_address": item.token_address,
                "reason": item.reason,
            }
            for item in skipped_profiles
        ]
        notes.extend(skip_notes)
        notes.extend(failed_notes)
        security_candidates = min(len(kept), max(0, security_limit)) if security_source else 0
        security_succeeded = 0
        security_failed = 0
        if security_source is not None:
            for address in kept[:security_candidates]:
                if _requested(should_stop):
                    notes.append({"reason": "shutdown"})
                    break
                try:
                    fetched = await security_source.fetch_report(address)
                except Exception as exc:
                    security_failed += 1
                    notes.append(
                        {
                            "reason": "security_fetch_error",
                            "token_address": address,
                            "error_type": type(exc).__name__,
                        }
                    )
                    continue
                stored_security = store.save_response(
                    run_id, fetched, now(), source=RUGCHECK_SOURCE
                )
                if (
                    fetched.http_status is not None
                    and 200 <= fetched.http_status < 300
                    and fetched.transport_error is None
                    and fetched.parse_error is None
                    and isinstance(fetched.parsed, dict)
                ):
                    store.save_security_evidence(
                        run_id,
                        address,
                        stored_security.raw_payload_id,
                        now(),
                        provider=RUGCHECK_SOURCE,
                    )
                    security_succeeded += 1
                else:
                    security_failed += 1
                    notes.append({"reason": "security_fetch_failed", "token_address": address})
        if shutdown or _requested(should_stop):
            notes.append({"reason": "shutdown"})
        return _close(
            store,
            run_id,
            now(),
            candidates=len(decisions),
            succeeded=succeeded,
            skipped=skipped,
            failed=failed,
            notes=notes,
            security_candidates=security_candidates,
            security_succeeded=security_succeeded,
            security_failed=security_failed,
        )
    finally:
        reset_collection_id(token)


def _close(
    store: CollectionStore,
    collection_id: uuid.UUID,
    finished_at: datetime,
    *,
    candidates: int,
    succeeded: int,
    skipped: int,
    failed: int,
    notes: list[dict[str, Any]],
    security_candidates: int = 0,
    security_succeeded: int = 0,
    security_failed: int = 0,
) -> CollectionSummary:
    status = _status(succeeded, failed + security_failed, notes)
    summary = None if not notes else json.dumps(
        {"notes": notes, "label": DEXSCREENER_OBSERVATION_LABEL}
    )
    store.finish_run(
        collection_id,
        finished_at=finished_at,
        status=status,
        candidates=candidates,
        succeeded=succeeded,
        skipped=skipped,
        failed=failed,
        error_summary=summary,
    )
    logger.info(
        "dex screener collection finished",
        extra={"status": status, "candidates": candidates},
    )
    return CollectionSummary(
        collection_id=collection_id,
        status=status,
        candidates=candidates,
        succeeded=succeeded,
        skipped=skipped,
        failed=failed,
        label=DEXSCREENER_OBSERVATION_LABEL,
        security_candidates=security_candidates,
        security_succeeded=security_succeeded,
        security_failed=security_failed,
    )


def _normalized(observation: PairObservation) -> NormalizedPair:
    return NormalizedPair(
        normalization_version=1,
        chain=observation.chain,
        pair_address=observation.pair_address,
        dex_id=observation.dex_id,
        base_address=observation.base_address,
        quote_address=observation.quote_address,
        price=observation.price,
        liquidity_usd=observation.liquidity,
        url=None,
        source_timestamp=None,
        windows=tuple(
            WindowObservation(
                window=metric.window,
                volume=metric.volume,
                buys=metric.buys,
                sells=metric.sells,
                price_change=metric.price_change,
            )
            for metric in observation.metrics
        ),
    )


def _failed_status(fetched: FetchResult) -> bool:
    return fetched.http_status is None or fetched.http_status >= 400


def _requested(should_stop: Callable[[], bool] | None) -> bool:
    return should_stop is not None and should_stop()


def _status(succeeded: int, failed: int, notes: list[dict[str, Any]]) -> str:
    """partial_success only after a technical failure or an interrupted run.

    A run that only skipped tokens, including no_pairs_returned, is success.
    An interrupted run with no successful token stays failed.
    """
    interrupted = any(note.get("reason") == "shutdown" for note in notes)
    if interrupted:
        return "partial_success" if succeeded else "failed"
    if failed and succeeded:
        return "partial_success"
    if failed:
        return "failed"
    return "success"
