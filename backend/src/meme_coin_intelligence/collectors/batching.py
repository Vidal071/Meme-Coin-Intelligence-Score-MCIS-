"""Split token addresses into provider-sized batches."""

from collections.abc import Sequence


def chunk_addresses(addresses: Sequence[str], batch_size: int) -> list[list[str]]:
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    chunks: list[list[str]] = []
    for start in range(0, len(addresses), batch_size):
        chunks.append(list(addresses[start : start + batch_size]))
    return chunks
