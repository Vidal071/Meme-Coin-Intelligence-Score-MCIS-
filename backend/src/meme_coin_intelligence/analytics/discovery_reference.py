"""Normalize sampled reference pages and compute observed-feed coverage."""

from dataclasses import dataclass
from datetime import datetime
from math import ceil
from typing import Any

from meme_coin_intelligence.collectors.addresses import is_valid_solana_address


@dataclass(frozen=True)
class ReferencePool:
    address: str
    created_at: datetime | None


def parse_reference_page(body: Any) -> list[ReferencePool]:
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        raise ValueError("reference page has no data list")
    parsed: list[ReferencePool] = []
    seen: set[str] = set()
    for item in body["data"]:
        if not isinstance(item, dict) or not isinstance(item.get("attributes"), dict):
            raise ValueError("malformed pool resource")
        attributes = item["attributes"]
        address = attributes.get("address")
        if not is_valid_solana_address(address):
            raise ValueError("invalid Solana pool address")
        raw_created = attributes.get("pool_created_at")
        created = None
        if raw_created is not None:
            if not isinstance(raw_created, str):
                raise ValueError("invalid pool_created_at")
            try:
                created = datetime.fromisoformat(raw_created.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("invalid pool_created_at") from exc
            if created.tzinfo is None:
                raise ValueError("pool_created_at needs timezone")
        if address in seen:
            raise ValueError("duplicate reference pool in page")
        seen.add(address)
        parsed.append(ReferencePool(address, created))
    return parsed


def summarize_coverage(
    reference: list[tuple[str, datetime]],
    candidates: dict[str, datetime],
) -> dict[str, int | float | None]:
    """Candidate time is first stored availability, not pair creation or raw fetch."""
    denominator = len(reference)
    matched = within_2m = within_5m = 0
    delays: list[int] = []
    for address, reference_time in reference:
        candidate_time = candidates.get(address)
        if candidate_time is None:
            continue
        matched += 1
        seconds = max(0, int((candidate_time - reference_time).total_seconds()))
        delays.append(seconds)
        within_2m += seconds <= 120
        within_5m += seconds <= 300
    ordered = sorted(delays)
    return {
        "reference_pairs": denominator,
        "matched_pairs": matched,
        "missing_pairs": denominator - matched,
        "coverage_pct": round(100 * matched / denominator, 2) if denominator else None,
        "within_2m_pct": round(100 * within_2m / denominator, 2) if denominator else None,
        "within_5m_pct": round(100 * within_5m / denominator, 2) if denominator else None,
        "matched_delay_p50_seconds": ordered[ceil(len(ordered) * .5) - 1] if ordered else None,
        "matched_delay_p90_seconds": ordered[ceil(len(ordered) * .9) - 1] if ordered else None,
    }
