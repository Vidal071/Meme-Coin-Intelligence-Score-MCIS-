from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.dialects import postgresql

from meme_coin_intelligence.analytics.discovery import (
    FirstObservation,
    first_observation_query,
    summarize_first_observations,
)

START = datetime(2026, 11, 28, tzinfo=UTC)


def observation(pair: str, delay: int | None, *, fetch_delay: int = 3) -> FirstObservation:
    return FirstObservation(
        pair,
        START - timedelta(seconds=delay) if delay is not None else None,
        START,
        START - timedelta(seconds=fetch_delay),
    )


def test_latency_buckets_and_missing_data_are_not_zero_filled() -> None:
    report = summarize_first_observations(
        [
            observation("a", 0),
            observation("b", 120),
            observation("c", 300),
            observation("d", 900),
            observation("e", None),
            observation("f", -5, fetch_delay=-1),
        ]
    )
    assert report.observed_pairs == 6
    assert report.pair_creation_time_missing == 1
    assert report.pair_creation_time_invalid == 1
    assert (report.delay_le_2m, report.delay_2m_to_5m, report.delay_gt_5m) == (2, 1, 1)
    assert (report.delay_p50_seconds, report.delay_p90_seconds) == (120, 900)
    assert report.fetch_to_snapshot_invalid == 1


def test_empty_sample_has_no_percentiles() -> None:
    report = summarize_first_observations([])
    assert report.observed_pairs == 0
    assert report.delay_p50_seconds is None
    assert report.fetch_to_snapshot_p50_seconds is None


def test_duplicate_pair_is_rejected() -> None:
    with pytest.raises(ValueError, match="one first observation"):
        summarize_first_observations([observation("a", 5), observation("a", 7)])


def test_naive_timestamp_is_rejected() -> None:
    with pytest.raises(ValueError, match="timezone"):
        summarize_first_observations(
            [FirstObservation("a", None, datetime(2026, 11, 28), START)]
        )


def test_query_filters_after_ranking_across_history() -> None:
    sql = str(
        first_observation_query(START, START + timedelta(days=1)).compile(
            dialect=postgresql.dialect()
        )
    )
    assert sql.index("row_number() OVER") < sql.index("observation_number =")
    assert "captured_at >=" in sql
    assert "pairs.chain =" in sql
