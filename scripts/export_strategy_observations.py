"""Export collector observations with point-in-time evidence; no database writes."""

import argparse
import csv
import os
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from meme_coin_intelligence.research.export import fetch_research_rows


def _time(raw: str) -> datetime:
    value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("times must include a timezone")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", required=True, type=_time)
    parser.add_argument("--until", required=True, type=_time)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.since >= args.until:
        parser.error("since must precede until")
    url = os.environ.get("DATABASE_URL")
    if not url:
        parser.error("DATABASE_URL is required")
    engine = create_engine(url)
    try:
        with Session(engine) as session:
            session.execute(text("SET TRANSACTION READ ONLY"))
            rows = fetch_research_rows(session, args.since, args.until)
            session.rollback()
    finally:
        engine.dispose()
    columns = (
        "token_address",
        "pair_address",
        "observed_at",
        "price_usd",
        "liquidity_usd",
        "volume_5m_usd",
        "buys_5m",
        "sells_5m",
        "security_pass",
        "execution_cost_pass",
        "decision_ready_at",
    )
    with args.output.open("w", newline="", encoding="utf-8") as output:
        writer = csv.writer(output)
        writer.writerow(columns)
        for item in rows:
            writer.writerow(
                [
                    getattr(item, column).isoformat()
                    if isinstance(getattr(item, column), datetime)
                    else ""
                    if getattr(item, column) is None
                    else str(getattr(item, column)).lower()
                    if isinstance(getattr(item, column), bool)
                    else str(getattr(item, column))
                    for column in columns
                ]
            )
    print(f"Exported {len(rows)} observations to {args.output}")


if __name__ == "__main__":
    main()
