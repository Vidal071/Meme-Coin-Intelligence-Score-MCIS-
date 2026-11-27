"""Bounded exponential backoff. Tenacity decides when to stop."""

import random


def select_delay(
    *,
    attempt: int,
    retry_after: float | None,
    initial_seconds: float,
    jitter_seconds: float,
    max_backoff_seconds: float,
    rng: random.Random | None = None,
) -> float:
    """Return the delay before the next attempt. Attempt 1 is the first failure."""
    if attempt < 1:
        raise ValueError("attempt must be at least 1")
    if retry_after is not None:
        return min(max_backoff_seconds, max(0.0, retry_after))
    exponential = min(max_backoff_seconds, initial_seconds * (2 ** (attempt - 1)))
    source = rng or random
    return min(max_backoff_seconds, exponential + source.uniform(0, jitter_seconds))


def parse_retry_after(header: str | None) -> float | None:
    if header is None:
        return None
    text = header.strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except ValueError:
        return None
    if seconds < 0:
        return None
    return seconds
