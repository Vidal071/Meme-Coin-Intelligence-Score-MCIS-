"""Read-only coverage of the observed GeckoTerminal new-pools sample."""

import argparse
import json
from datetime import UTC, datetime, timedelta
from itertools import pairwise

from meme_coin_intelligence.analytics.discovery_reference import summarize_coverage
from meme_coin_intelligence.core.config import get_settings
from meme_coin_intelligence.db.models import (
    DiscoveryReferencePoll,
    DiscoveryReferencePool,
    Pair,
    TokenSnapshot,
)
from meme_coin_intelligence.db.session import create_db_engine
from sqlalchemy import func, select, text


def measure(connection, start: datetime, end: datetime) -> dict:
    polls = connection.execute(
        select(DiscoveryReferencePoll.observed_at, DiscoveryReferencePoll.page,
               DiscoveryReferencePoll.status)
        .where(DiscoveryReferencePoll.observed_at >= start,
               DiscoveryReferencePoll.observed_at <= end)
    ).all()
    first = (
        select(DiscoveryReferencePool.pair_address,
               func.min(DiscoveryReferencePoll.observed_at).label("first_seen"))
        .join(DiscoveryReferencePoll, DiscoveryReferencePoll.id == DiscoveryReferencePool.poll_id)
        .where(DiscoveryReferencePoll.observed_at <= end,
               DiscoveryReferencePoll.status == "success")
        .group_by(DiscoveryReferencePool.pair_address)
        .subquery()
    )
    reference = connection.execute(
        select(first.c.pair_address, first.c.first_seen)
        .where(first.c.first_seen >= start)
    ).all()
    # Rank against all prior snapshots; a pair discovered before the window must
    # not be presented as newly discovered in this window.
    candidate_rows = connection.execute(
        select(Pair.pair_address, func.min(TokenSnapshot.available_at))
        .join(TokenSnapshot, TokenSnapshot.pair_id == Pair.id)
        .where(Pair.chain == "solana", TokenSnapshot.available_at.is_not(None),
               TokenSnapshot.available_at <= end)
        .group_by(Pair.pair_address)
    ).all()
    first_candidates = dict(candidate_rows)
    result = summarize_coverage(reference, first_candidates)
    successful_page1 = sorted(time for time, page, status in polls
                              if page == 1 and status == "success")
    gaps = [(b - a).total_seconds() for a, b in pairwise(successful_page1)]
    result.update(
        poll_attempts=len(polls),
        successful_page1_polls=len(successful_page1),
        failed_polls=sum(status == "failed" for _, _, status in polls),
        maximum_page1_gap_seconds=max(gaps) if gaps else None,
        first_page1_poll_at=successful_page1[0].isoformat() if successful_page1 else None,
        last_page1_poll_at=successful_page1[-1].isoformat() if successful_page1 else None,
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()
    if not 1 <= args.days <= 90:
        parser.error("--days must be between 1 and 90")
    end = datetime.now(UTC)
    engine = create_db_engine(get_settings().database_url)
    try:
        with engine.connect() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            report = measure(connection, end - timedelta(days=args.days), end)
    finally:
        engine.dispose()
    print(json.dumps({
        "as_of": end.isoformat(), "window_days": args.days,
        "scope": "pairs first sampled on GeckoTerminal Solana new_pools during the window",
        "all_solana_onchain_coverage_pct": None,
        "note": "The public feed is cached and paginated; absent pools and offline intervals "
                "cannot be counted. Percentages apply only to sampled reference pools. "
                "Pair addresses match exactly; first stored available_at is the MCIS observation.",
        **report,
    }, indent=2))


if __name__ == "__main__":
    main()
