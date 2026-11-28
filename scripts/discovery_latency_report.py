"""Read-only report of first stored Solana pair observations over the last N days."""

import argparse
import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from meme_coin_intelligence.analytics.discovery import (
    FirstObservation,
    first_observation_query,
    summarize_first_observations,
)
from meme_coin_intelligence.core.config import get_settings
from meme_coin_intelligence.db.session import create_db_engine


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=7, help="Reporting window, 1–90 days")
    args = parser.parse_args()
    if not 1 <= args.days <= 90:
        parser.error("--days must be between 1 and 90")
    end = datetime.now(UTC)
    engine = create_db_engine(get_settings().database_url)
    try:
        with engine.connect() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            records = connection.execute(
                first_observation_query(end - timedelta(days=args.days), end)
            )
            rows = [FirstObservation(*record) for record in records]
            summary = summarize_first_observations(rows)
    finally:
        engine.dispose()
    print(
        json.dumps(
            {
                "as_of": end.isoformat(),
                "window_days": args.days,
                "source": "stored_solana_pairs_only",
                "coverage_of_all_new_pairs": None,
                "scope_note": (
                    "Delay uses provider pair_created_at versus first stored snapshot; "
                    "no independent pair universe or dashboard visibility time is available."
                ),
                **summary.as_dict(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
