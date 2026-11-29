"""Read-only Helius DAS token-account page client."""

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt

from meme_coin_intelligence.collectors.rate_limit import SlidingWindowLimiter
from meme_coin_intelligence.collectors.retrying import parse_retry_after, select_delay
from meme_coin_intelligence.collectors.source import FetchResult
from meme_coin_intelligence.core.config import Settings


@dataclass(frozen=True)
class HeliusConfig:
    base_url: str
    api_key: str
    das_rate_limit_per_second: int
    page_size: int
    timeout_seconds: float
    max_retry: int
    retry_initial_seconds: float
    retry_jitter_seconds: float
    retry_max_backoff_seconds: float

    @classmethod
    def from_settings(cls, settings: Settings) -> "HeliusConfig":
        return cls(
            base_url=settings.helius_base_url,
            api_key=settings.helius_api_key,
            das_rate_limit_per_second=settings.helius_das_rate_limit_per_second,
            page_size=settings.helius_token_accounts_page_size,
            timeout_seconds=settings.collector_timeout_seconds,
            max_retry=settings.collector_max_retry,
            retry_initial_seconds=settings.collector_retry_initial_seconds,
            retry_jitter_seconds=settings.collector_retry_jitter_seconds,
            retry_max_backoff_seconds=settings.collector_retry_max_backoff_seconds,
        )


class RetryableStatus(Exception):
    def __init__(self, status_code: int, body: bytes, retry_after: float | None) -> None:
        super().__init__(f"retryable status {status_code}")
        self.status_code, self.body, self.retry_after = status_code, body, retry_after


class HeliusClient:
    """Fetch one paginated getTokenAccounts response; callers own scan completeness."""

    def __init__(
        self,
        config: HeliusConfig,
        http_client: httpx.AsyncClient | None = None,
        *,
        limiter: SlidingWindowLimiter | None = None,
        delay_for: Any | None = None,
    ) -> None:
        self._config = config
        self._http = http_client
        self._owns_client = http_client is None
        self._limiter = limiter or SlidingWindowLimiter(
            config.das_rate_limit_per_second, period_seconds=1.0
        )
        self._delay_for = delay_for or self._configured_delay

    async def aclose(self) -> None:
        if self._owns_client and self._http is not None:
            await self._http.aclose()

    async def fetch_token_accounts(self, mint: str, page: int = 1) -> FetchResult:
        if not self._config.api_key:
            raise RuntimeError("HELIUS_API_KEY is required for holder scans")
        if not mint.strip() or page < 1:
            raise ValueError("mint must be nonblank and page must start at 1")
        params = {"method": "getTokenAccounts", "mint": mint,
                  "page": page, "limit": self._config.page_size}
        payload = {
            "jsonrpc": "2.0",
            "id": "mcis-holder-scan",
            "method": "getTokenAccounts",
            "params": {"mint": mint, "page": page, "limit": self._config.page_size},
        }
        try:
            async for attempt in AsyncRetrying(
                retry=retry_if_exception_type((httpx.TimeoutException, httpx.TransportError,
                                                RetryableStatus)),
                stop=stop_after_attempt(self._config.max_retry + 1),
                wait=self._wait,
                reraise=True,
            ):
                with attempt:
                    await self._limiter.acquire()
                    response = await self._client().post(
                        self._url(), json=payload, params={"api-key": self._config.api_key}
                    )
                    if response.status_code == 429 or response.status_code >= 500:
                        raise RetryableStatus(response.status_code, response.content,
                                              parse_retry_after(response.headers.get("Retry-After")))
                    result = _result("/", params, response.status_code, response.content, None)
                    if isinstance(result.parsed, dict) and "error" in result.parsed:
                        return FetchResult(result.endpoint, result.request_params,
                                           result.http_status, result.raw_body, result.parsed,
                                           "JSONRPCError", result.transport_error)
                    return result
        except RetryableStatus as exc:
            return _result("/", params, exc.status_code, exc.body, None)
        except httpx.TimeoutException:
            return _result("/", params, None, b"", "timeout")
        except httpx.TransportError as exc:
            return _result("/", params, None, b"", type(exc).__name__)

    async def fetch_mint_account(self, mint: str) -> FetchResult:
        """Read a mint account using Solana RPC's parsed representation."""
        return await self._fetch_account(mint, encoding="jsonParsed", address_field="mint")

    async def fetch_pool_account(self, address: str) -> FetchResult:
        return await self._fetch_account(address, encoding="base64", address_field="pool")

    async def _fetch_account(
        self, address: str, *, encoding: str, address_field: str
    ) -> FetchResult:
        if not self._config.api_key:
            raise RuntimeError("HELIUS_API_KEY is required for account reads")
        if not address.strip():
            raise ValueError("account address must not be blank")
        params = {
            "method": "getAccountInfo",
            address_field: address,
            "encoding": encoding,
            "commitment": "finalized",
        }
        payload = {
            "jsonrpc": "2.0",
            "id": "mcis-mint-authority",
            "method": "getAccountInfo",
            "params": [address, {"encoding": encoding, "commitment": "finalized"}],
        }
        try:
            async for attempt in AsyncRetrying(
                retry=retry_if_exception_type((httpx.TimeoutException, httpx.TransportError,
                                                RetryableStatus)),
                stop=stop_after_attempt(self._config.max_retry + 1),
                wait=self._wait,
                reraise=True,
            ):
                with attempt:
                    await self._limiter.acquire()
                    response = await self._client().post(
                        self._url(), json=payload, params={"api-key": self._config.api_key}
                    )
                    if response.status_code == 429 or response.status_code >= 500:
                        raise RetryableStatus(
                            response.status_code,
                            response.content,
                            parse_retry_after(response.headers.get("Retry-After")),
                        )
                    result = _result("/", params, response.status_code, response.content, None)
                    if isinstance(result.parsed, dict) and "error" in result.parsed:
                        return FetchResult(
                            result.endpoint, result.request_params, result.http_status,
                            result.raw_body, result.parsed, "JSONRPCError", result.transport_error
                        )
                    return result
        except RetryableStatus as exc:
            return _result("/", params, exc.status_code, exc.body, None)
        except httpx.TimeoutException:
            return _result("/", params, None, b"", "timeout")
        except httpx.TransportError as exc:
            return _result("/", params, None, b"", type(exc).__name__)

    def _wait(self, state: Any) -> float:
        exc = state.outcome.exception()
        retry_after = exc.retry_after if isinstance(exc, RetryableStatus) else None
        return self._delay_for(attempt=state.attempt_number, retry_after=retry_after)

    def _configured_delay(self, *, attempt: int, retry_after: float | None) -> float:
        return select_delay(attempt=attempt, retry_after=retry_after,
                            initial_seconds=self._config.retry_initial_seconds,
                            jitter_seconds=self._config.retry_jitter_seconds,
                            max_backoff_seconds=self._config.retry_max_backoff_seconds)

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(self._config.timeout_seconds), verify=True,
                follow_redirects=False,
                headers={"Accept": "application/json", "Content-Type": "application/json",
                         "User-Agent": "meme-coin-intelligence/0.1"},
            )
        return self._http

    def _url(self) -> str:
        return self._config.base_url.rstrip("/") + "/"


def _result(path: str, params: dict[str, Any], status: int | None, body: bytes,
            transport_error: str | None) -> FetchResult:
    parsed: Any | None = None
    parse_error: str | None = None
    if transport_error is None and body:
        try:
            parsed = json.loads(body, parse_float=Decimal)
        except json.JSONDecodeError as exc:
            parse_error = type(exc).__name__
    elif transport_error is None:
        parse_error = "EmptyResponse"
    return FetchResult(path, params, status, body, parsed, parse_error, transport_error)
