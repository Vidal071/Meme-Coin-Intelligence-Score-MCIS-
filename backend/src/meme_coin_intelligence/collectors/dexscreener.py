"""DEX Screener HTTP client. Limits and paths come from config."""

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import httpx
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt

from meme_coin_intelligence.collectors.rate_limit import SlidingWindowLimiter
from meme_coin_intelligence.collectors.retrying import parse_retry_after, select_delay
from meme_coin_intelligence.collectors.source import FetchResult
from meme_coin_intelligence.core.config import Settings

_RETRYABLE_STATUS = {429}


@dataclass(frozen=True)
class DexScreenerConfig:
    base_url: str
    token_profiles_path: str
    tokens_path: str
    profile_rate_limit_per_minute: int
    tokens_rate_limit_per_minute: int
    token_batch_size: int
    timeout_seconds: float
    max_retry: int
    retry_initial_seconds: float
    retry_jitter_seconds: float
    retry_max_backoff_seconds: float

    @classmethod
    def from_settings(cls, settings: Settings) -> "DexScreenerConfig":
        return cls(
            base_url=settings.dexscreener_base_url,
            token_profiles_path=settings.dexscreener_token_profiles_path,
            tokens_path=settings.dexscreener_tokens_path,
            profile_rate_limit_per_minute=settings.dexscreener_profile_rate_limit_per_minute,
            tokens_rate_limit_per_minute=settings.dexscreener_tokens_rate_limit_per_minute,
            token_batch_size=settings.dexscreener_token_batch_size,
            timeout_seconds=settings.collector_timeout_seconds,
            max_retry=settings.collector_max_retry,
            retry_initial_seconds=settings.collector_retry_initial_seconds,
            retry_jitter_seconds=settings.collector_retry_jitter_seconds,
            retry_max_backoff_seconds=settings.collector_retry_max_backoff_seconds,
        )


class RetryableStatus(Exception):
    def __init__(self, status_code: int, body: bytes, retry_after: float | None) -> None:
        super().__init__(f"retryable status {status_code}")
        self.status_code = status_code
        self.body = body
        self.retry_after = retry_after


class DexScreenerClient:
    """Async DEX Screener reader. It does not persist or normalize."""

    def __init__(
        self,
        config: DexScreenerConfig,
        http_client: httpx.AsyncClient | None = None,
        *,
        profile_limiter: SlidingWindowLimiter | None = None,
        tokens_limiter: SlidingWindowLimiter | None = None,
        delay_for: Any | None = None,
    ) -> None:
        self._config = config
        self._http = http_client
        self._owns_client = http_client is None
        self._profile_limiter = profile_limiter or SlidingWindowLimiter(
            config.profile_rate_limit_per_minute
        )
        self._tokens_limiter = tokens_limiter or SlidingWindowLimiter(
            config.tokens_rate_limit_per_minute
        )
        self._delay_for = delay_for or _configured_delay(config)

    async def aclose(self) -> None:
        if self._owns_client and self._http is not None:
            await self._http.aclose()

    async def fetch_latest_token_profiles(self) -> FetchResult:
        path = self._config.token_profiles_path
        return await self._get(path, {}, self._profile_limiter)

    async def fetch_token_pairs(self, chain_id: str, token_addresses: list[str]) -> FetchResult:
        if len(token_addresses) > self._config.token_batch_size:
            raise ValueError("token batch exceeds the configured DEX Screener batch size")
        joined = ",".join(quote(address, safe="") for address in token_addresses)
        path = self._config.tokens_path.format(
            chain_id=quote(chain_id, safe=""),
            token_addresses=joined,
        )
        params = {"chain_id": chain_id, "token_addresses": list(token_addresses)}
        return await self._get(path, params, self._tokens_limiter)

    async def _get(
        self,
        path: str,
        params: dict[str, Any],
        limiter: SlidingWindowLimiter,
    ) -> FetchResult:
        attempts = self._config.max_retry + 1
        try:
            retryable = (httpx.TimeoutException, httpx.TransportError, RetryableStatus)
            async for attempt in AsyncRetrying(
                retry=retry_if_exception_type(retryable),
                stop=stop_after_attempt(attempts),
                wait=self._wait,
                reraise=True,
            ):
                with attempt:
                    await limiter.acquire()
                    response = await self._client().get(self._url(path))
                    if response.status_code == 429 or response.status_code >= 500:
                        raise RetryableStatus(
                            response.status_code,
                            response.content,
                            parse_retry_after(response.headers.get("Retry-After")),
                        )
                    return _result(path, params, response.status_code, response.content, None)
        except RetryableStatus as exc:
            return _result(path, params, exc.status_code, exc.body, None)
        except httpx.TimeoutException:
            return _result(path, params, None, b"", "timeout")
        except httpx.TransportError as exc:
            return _result(path, params, None, b"", exc.__class__.__name__)

    def _wait(self, retry_state: Any) -> float:
        exc = retry_state.outcome.exception()
        retry_after = exc.retry_after if isinstance(exc, RetryableStatus) else None
        return self._delay_for(attempt=retry_state.attempt_number, retry_after=retry_after)

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(self._config.timeout_seconds),
                verify=True,
                follow_redirects=False,
                headers={"Accept": "application/json", "User-Agent": "meme-coin-intelligence/0.1"},
            )
        return self._http

    def _url(self, path: str) -> str:
        return self._config.base_url.rstrip("/") + "/" + path.lstrip("/")


def _configured_delay(config: DexScreenerConfig):
    def delay(*, attempt: int, retry_after: float | None) -> float:
        return select_delay(
            attempt=attempt,
            retry_after=retry_after,
            initial_seconds=config.retry_initial_seconds,
            jitter_seconds=config.retry_jitter_seconds,
            max_backoff_seconds=config.retry_max_backoff_seconds,
        )

    return delay


def _result(
    path: str,
    params: dict[str, Any],
    status: int | None,
    body: bytes,
    transport_error: str | None,
) -> FetchResult:
    parsed: Any | None = None
    parse_error: str | None = None
    if transport_error is None and body:
        try:
            parsed = json.loads(body, parse_float=Decimal)
        except json.JSONDecodeError as exc:
            parse_error = exc.__class__.__name__
    elif transport_error is None and not body:
        parse_error = "empty_body"
    return FetchResult(
        endpoint=path,
        request_params=params,
        http_status=status,
        raw_body=body,
        parsed=parsed,
        parse_error=parse_error,
        transport_error=transport_error,
    )
