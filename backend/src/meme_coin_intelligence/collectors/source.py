"""Provider-neutral fetch result."""

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class FetchResult:
    endpoint: str
    request_params: dict[str, Any]
    http_status: int | None
    raw_body: bytes
    parsed: Any | None
    parse_error: str | None
    transport_error: str | None


class MarketDataSource(Protocol):
    """A market source such as DEX Screener or, later, GeckoTerminal."""

    async def fetch_latest_token_profiles(self) -> FetchResult:
        """Return the latest promoted token profiles."""

    async def fetch_token_pairs(self, chain_id: str, token_addresses: list[str]) -> FetchResult:
        """Return pairs for one batch of token addresses."""
