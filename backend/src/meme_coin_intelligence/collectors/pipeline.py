"""Collect observed DEX Screener profiles and their pairs."""

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from meme_coin_intelligence.analytics.authorities import normalize_mint_authorities
from meme_coin_intelligence.analytics.candles import normalize_minute_candles
from meme_coin_intelligence.analytics.holders import (
    aggregate_token_account_pages,
    holder_balance_coverage,
)
from meme_coin_intelligence.analytics.pool_vaults import match_pumpswap_vault
from meme_coin_intelligence.collectors.batching import chunk_addresses
from meme_coin_intelligence.collectors.geckoterminal import GeckoTerminalClient
from meme_coin_intelligence.collectors.helius import HeliusClient
from meme_coin_intelligence.collectors.labels import (
    DEXSCREENER_OBSERVATION_LABEL,
    GECKOTERMINAL_SOURCE,
    HELIUS_SOURCE,
    RUGCHECK_SOURCE,
    SOLANA_RPC_SOURCE,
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
    holder_candidates: int = 0
    holder_succeeded: int = 0
    holder_failed: int = 0
    holder_incomplete: int = 0
    authority_candidates: int = 0
    authority_succeeded: int = 0
    authority_failed: int = 0
    candle_candidates: int = 0
    candle_succeeded: int = 0
    candle_failed: int = 0
    candles_stored: int = 0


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
    holder_source: HeliusClient | None = None,
    holder_limit: int = 0,
    holder_max_pages: int = 20,
    authority_source: HeliusClient | None = None,
    authority_limit: int = 0,
    candle_source: GeckoTerminalClient | None = None,
    candle_limit: int = 0,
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
        selected_pairs: dict[str, str] = {}
        pumpswap_pairs: dict[str, str] = {}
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
                normalized = [_normalized(item) for item in observations]
                primary_v2 = resolve_primary_v2(address, normalized)
                if primary_v2.status == "selected" and primary_v2.pair_address:
                    selected_pairs[address] = primary_v2.pair_address
                    if any(
                        item.pair_address == primary_v2.pair_address and item.dex_id == "pumpswap"
                        for item in observations
                    ):
                        pumpswap_pairs[address] = primary_v2.pair_address
                if saved:
                    store.record_primary_decision(run_id, saved, primary_v2)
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
                    fetched = await security_source.fetch_summary(address)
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
                        normalized_evidence={
                            "rugcheck_summary": normalize_rugcheck_summary(fetched.parsed)
                        },
                    )
                    security_succeeded += 1
                else:
                    security_failed += 1
                    notes.append({"reason": "security_fetch_failed", "token_address": address})
        holder_candidates = min(len(kept), max(0, holder_limit)) if holder_source else 0
        holder_succeeded = 0
        holder_failed = 0
        holder_incomplete = 0
        if holder_source is not None:
            for address in kept[:holder_candidates]:
                page_results: list[FetchResult] = []
                first_raw_payload_id = None
                provider_failed = False
                for page_number in range(1, max(1, holder_max_pages) + 1):
                    if _requested(should_stop):
                        notes.append({"reason": "shutdown"})
                        break
                    try:
                        fetched = await holder_source.fetch_token_accounts(address, page_number)
                    except Exception as exc:
                        holder_failed += 1
                        provider_failed = True
                        notes.append(
                            {
                                "reason": "holder_fetch_error",
                                "token_address": address,
                                "error_type": type(exc).__name__,
                            }
                        )
                        break
                    stored_holder = store.save_response(
                        run_id, fetched, now(), source=HELIUS_SOURCE
                    )
                    if first_raw_payload_id is None:
                        first_raw_payload_id = stored_holder.raw_payload_id
                    page_results.append(fetched)
                    if (
                        fetched.http_status is None
                        or not 200 <= fetched.http_status < 300
                        or fetched.transport_error is not None
                        or fetched.parse_error is not None
                        or _holder_page_count(fetched) is None
                    ):
                        holder_failed += 1
                        provider_failed = True
                        notes.append(
                            {"reason": "holder_page_invalid", "token_address": address}
                        )
                        break
                    required_pages = _holder_page_count(fetched)
                    if required_pages is not None and page_number >= required_pages:
                        break
                distribution = aggregate_token_account_pages(
                    page_results, max_pages=max(1, holder_max_pages)
                )
                holder_scan = distribution.as_dict()
                remaining = distribution
                pool = pumpswap_pairs.get(address)
                if distribution.complete and pool and not _requested(should_stop):
                    fetched_pool = await holder_source.fetch_pool_account(pool)
                    pool_raw = store.save_response(
                        run_id, fetched_pool, now(), source=HELIUS_SOURCE
                    )
                    accounts = [
                        account
                        for page in page_results
                        for account in page.parsed["result"]["token_accounts"]
                    ]
                    vault = match_pumpswap_vault(
                        fetched_pool.parsed
                        if fetched_pool.http_status == 200
                        and fetched_pool.parse_error is None
                        and fetched_pool.transport_error is None
                        else None,
                        pool=pool,
                        mint=address,
                        accounts=accounts,
                    )
                    if vault is not None:
                        adjusted = aggregate_token_account_pages(
                            page_results,
                            max_pages=max(1, holder_max_pages),
                            excluded_accounts=frozenset({vault["vault"]}),
                        )
                        remaining = adjusted
                        holder_scan["pumpswap_vault_adjustment"] = {
                            "excluded_account": vault["vault"],
                            "top10_holder_pct": adjusted.as_dict()["top10_holder_pct"],
                        }
                        store.save_security_evidence(
                            run_id,
                            address,
                            pool_raw.raw_payload_id,
                            now(),
                            provider="pumpswap_vault",
                            normalized_evidence={
                                "pool_vault": vault,
                                "holder_raw_payload_id": str(first_raw_payload_id),
                            },
                        )
                holder_scan["balance_coverage"] = holder_balance_coverage(distribution, remaining)
                if first_raw_payload_id is not None:
                    store.save_security_evidence(
                        run_id,
                        address,
                        first_raw_payload_id,
                        now(),
                        provider=HELIUS_SOURCE,
                        normalized_evidence={"holder_scan": holder_scan},
                    )
                if distribution.complete:
                    holder_succeeded += 1
                elif not provider_failed:
                    holder_incomplete += 1
                    notes.append(
                        {
                            "reason": "holder_scan_incomplete",
                            "token_address": address,
                            "detail": distribution.reason,
                        }
                    )
        authority_candidates = (
            min(len(kept), max(0, authority_limit)) if authority_source else 0
        )
        authority_succeeded = 0
        authority_failed = 0
        if authority_source is not None:
            for address in kept[:authority_candidates]:
                if _requested(should_stop):
                    notes.append({"reason": "shutdown"})
                    break
                try:
                    fetched_authority = await authority_source.fetch_mint_account(address)
                except Exception as exc:
                    authority_failed += 1
                    notes.append(
                        {
                            "reason": "authority_fetch_error",
                            "token_address": address,
                            "error_type": type(exc).__name__,
                        }
                    )
                    continue
                stored_authority = store.save_response(
                    run_id, fetched_authority, now(), source=HELIUS_SOURCE
                )
                evidence = normalize_mint_authorities(fetched_authority)
                store.save_security_evidence(
                    run_id,
                    address,
                    stored_authority.raw_payload_id,
                    now(),
                    provider=SOLANA_RPC_SOURCE,
                    normalized_evidence={"mint_authorities": evidence},
                )
                if evidence["complete"]:
                    authority_succeeded += 1
                else:
                    authority_failed += 1
                    notes.append(
                        {
                            "reason": "authority_evidence_incomplete",
                            "token_address": address,
                            "detail": evidence["reason"],
                        }
                    )
        candle_targets = (
            [address for address in kept if address in selected_pairs][: max(0, candle_limit)]
            if candle_source is not None
            else []
        )
        candle_candidates = len(candle_targets)
        candle_succeeded = 0
        candle_failed = 0
        candles_stored = 0
        if candle_source is not None:
            for address in candle_targets:
                if _requested(should_stop):
                    notes.append({"reason": "shutdown"})
                    break
                pair_address = selected_pairs[address]
                try:
                    fetched_candles = await candle_source.fetch_minute_ohlcv(
                        pair_address, address
                    )
                except Exception as exc:
                    candle_failed += 1
                    notes.append(
                        {
                            "reason": "candle_fetch_error",
                            "token_address": address,
                            "error_type": type(exc).__name__,
                        }
                    )
                    continue
                stored_candles = store.save_response(
                    run_id, fetched_candles, now(), source=GECKOTERMINAL_SOURCE
                )
                candles = normalize_minute_candles(fetched_candles.parsed)
                if (
                    fetched_candles.http_status is None
                    or not 200 <= fetched_candles.http_status < 300
                    or fetched_candles.transport_error is not None
                    or fetched_candles.parse_error is not None
                    or not candles
                ):
                    candle_failed += 1
                    notes.append(
                        {"reason": "candle_response_invalid", "token_address": address}
                    )
                    continue
                candles_stored += store.save_candles(
                    run_id,
                    address,
                    pair_address,
                    stored_candles.raw_payload_id,
                    now(),
                    candles,
                )
                candle_succeeded += 1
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
            holder_candidates=holder_candidates,
            holder_succeeded=holder_succeeded,
            holder_failed=holder_failed,
            holder_incomplete=holder_incomplete,
            authority_candidates=authority_candidates,
            authority_succeeded=authority_succeeded,
            authority_failed=authority_failed,
            candle_candidates=candle_candidates,
            candle_succeeded=candle_succeeded,
            candle_failed=candle_failed,
            candles_stored=candles_stored,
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
    holder_candidates: int = 0,
    holder_succeeded: int = 0,
    holder_failed: int = 0,
    holder_incomplete: int = 0,
    authority_candidates: int = 0,
    authority_succeeded: int = 0,
    authority_failed: int = 0,
    candle_candidates: int = 0,
    candle_succeeded: int = 0,
    candle_failed: int = 0,
    candles_stored: int = 0,
) -> CollectionSummary:
    status = _status(
        succeeded,
        failed + security_failed + holder_failed + authority_failed + candle_failed,
        notes,
    )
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
        holder_candidates=holder_candidates,
        holder_succeeded=holder_succeeded,
        holder_failed=holder_failed,
        holder_incomplete=holder_incomplete,
        authority_candidates=authority_candidates,
        authority_succeeded=authority_succeeded,
        authority_failed=authority_failed,
        candle_candidates=candle_candidates,
        candle_succeeded=candle_succeeded,
        candle_failed=candle_failed,
        candles_stored=candles_stored,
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


def _holder_page_count(fetched: FetchResult) -> int | None:
    if not isinstance(fetched.parsed, dict):
        return None
    result = fetched.parsed.get("result")
    if not isinstance(result, dict):
        return None
    total, limit = result.get("total"), result.get("limit")
    if (
        isinstance(total, bool)
        or not isinstance(total, int)
        or total < 0
        or isinstance(limit, bool)
        or not isinstance(limit, int)
        or limit <= 0
    ):
        return None
    return max(1, (total + limit - 1) // limit)


def normalize_rugcheck_summary(payload: Any) -> dict[str, Any] | None:
    """Whitelist documented RugCheck summary fields without interpreting risk."""
    if not isinstance(payload, dict):
        return None

    def integer(value: Any) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def number(value: Any) -> str | None:
        if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
            return None
        converted = Decimal(str(value))
        return str(converted) if converted.is_finite() else None

    risks: list[dict[str, Any]] | None = None
    raw_risks = payload.get("risks")
    if isinstance(raw_risks, list):
        risks = []
        for risk in raw_risks:
            if not isinstance(risk, dict):
                continue
            risks.append(
                {
                    "description": (
                        risk.get("description")
                        if isinstance(risk.get("description"), str)
                        else None
                    ),
                    "level": risk.get("level") if isinstance(risk.get("level"), str) else None,
                    "name": risk.get("name") if isinstance(risk.get("name"), str) else None,
                    "score": integer(risk.get("score")),
                    "value": risk.get("value") if isinstance(risk.get("value"), str) else None,
                }
            )
    return {
        "provider_score_raw": integer(payload.get("score")),
        "provider_score_normalised": integer(payload.get("score_normalised")),
        "lp_locked_pct": number(payload.get("lpLockedPct")),
        "token_program": (
            payload.get("tokenProgram") if isinstance(payload.get("tokenProgram"), str) else None
        ),
        "token_type": (
            payload.get("tokenType") if isinstance(payload.get("tokenType"), str) else None
        ),
        "provider_error": payload.get("error") if isinstance(payload.get("error"), str) else None,
        "risks": risks,
    }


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
