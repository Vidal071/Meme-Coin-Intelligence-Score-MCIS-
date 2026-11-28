"""First-observation latency from provider pair timestamps, without coverage claims."""

from dataclasses import asdict, dataclass
from datetime import datetime
from math import ceil

from sqlalchemy import func, select

from meme_coin_intelligence.db.models import Pair, RawPayload, TokenSnapshot


@dataclass(frozen=True)
class FirstObservation:
    pair_address: str
    pair_created_at: datetime | None
    captured_at: datetime
    fetched_at: datetime


@dataclass(frozen=True)
class DiscoverySummary:
    observed_pairs: int
    pair_creation_time_missing: int
    pair_creation_time_invalid: int
    delay_le_2m: int
    delay_2m_to_5m: int
    delay_gt_5m: int
    delay_p50_seconds: int | None
    delay_p90_seconds: int | None
    fetch_to_snapshot_p50_seconds: int | None
    fetch_to_snapshot_invalid: int

    def as_dict(self) -> dict:
        return asdict(self)


def first_observation_query(start: datetime, end: datetime):
    """Rank across all history before applying the reporting window."""
    ranked = (
        select(
            Pair.pair_address,
            TokenSnapshot.pair_created_at,
            TokenSnapshot.captured_at,
            RawPayload.fetched_at,
            func.row_number()
            .over(
                partition_by=Pair.id,
                order_by=(TokenSnapshot.captured_at, TokenSnapshot.id),
            )
            .label("observation_number"),
        )
        .select_from(TokenSnapshot)
        .join(Pair, Pair.id == TokenSnapshot.pair_id)
        .join(RawPayload, RawPayload.id == TokenSnapshot.raw_payload_id)
        .where(Pair.chain == "solana", TokenSnapshot.captured_at <= end)
        .subquery()
    )
    return (
        select(
            ranked.c.pair_address,
            ranked.c.pair_created_at,
            ranked.c.captured_at,
            ranked.c.fetched_at,
        )
        .where(ranked.c.observation_number == 1, ranked.c.captured_at >= start)
        .order_by(ranked.c.captured_at, ranked.c.pair_address)
    )


def summarize_first_observations(rows: list[FirstObservation]) -> DiscoverySummary:
    """Use nearest-rank percentiles; unknown or contradictory timestamps stay excluded."""
    if len({row.pair_address for row in rows}) != len(rows):
        raise ValueError("one first observation per pair is required")
    delays: list[int] = []
    processing: list[int] = []
    missing = invalid = processing_invalid = 0
    le_2m = to_5m = gt_5m = 0
    for row in rows:
        if any(
            timestamp.tzinfo is None
            for timestamp in (row.captured_at, row.fetched_at, row.pair_created_at)
            if timestamp is not None
        ):
            raise ValueError("all timestamps require a timezone")
        fetch_delay = (row.captured_at - row.fetched_at).total_seconds()
        if fetch_delay < 0:
            processing_invalid += 1
        else:
            processing.append(int(fetch_delay))
        if row.pair_created_at is None:
            missing += 1
            continue
        delay = (row.captured_at - row.pair_created_at).total_seconds()
        if delay < 0:
            invalid += 1
            continue
        value = int(delay)
        delays.append(value)
        if delay <= 120:
            le_2m += 1
        elif delay <= 300:
            to_5m += 1
        else:
            gt_5m += 1
    return DiscoverySummary(
        observed_pairs=len(rows),
        pair_creation_time_missing=missing,
        pair_creation_time_invalid=invalid,
        delay_le_2m=le_2m,
        delay_2m_to_5m=to_5m,
        delay_gt_5m=gt_5m,
        delay_p50_seconds=_percentile(delays, 50),
        delay_p90_seconds=_percentile(delays, 90),
        fetch_to_snapshot_p50_seconds=_percentile(processing, 50),
        fetch_to_snapshot_invalid=processing_invalid,
    )


def _percentile(values: list[int], percentage: int) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[ceil(len(ordered) * percentage / 100) - 1]
