"""Read-only RugCheck token report client."""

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


@dataclass(frozen=True)
class RugCheckConfig:
    base_url: str
    report_path: str
    summary_path: str
    rate_limit_per_minute: int
    api_key: str
    timeout_seconds: float
    max_retry: int
    retry_initial_seconds: float
    retry_jitter_seconds: float
    retry_max_backoff_seconds: float

    @classmethod
    def from_settings(cls, settings: Settings) -> "RugCheckConfig":
        return cls(
            base_url=settings.rugcheck_base_url,
            report_path=settings.rugcheck_report_path,
            summary_path=settings.rugcheck_summary_path,
            rate_limit_per_minute=settings.rugcheck_rate_limit_per_minute,
            api_key=settings.rugcheck_api_key,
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


class RugCheckClient:
    """Fetch raw reports; interpretation and scoring are separate concerns."""

    def __init__(
        self,
        config: RugCheckConfig,
        http_client: httpx.AsyncClient | None = None,
        *,
        limiter: SlidingWindowLimiter | None = None,
        delay_for: Any | None = None,
    ) -> None:
        self._config = config
        self._http = http_client
        self._owns_client = http_client is None
        self._limiter = limiter or SlidingWindowLimiter(config.rate_limit_per_minute)
        self._delay_for = delay_for or self._configured_delay

    async def aclose(self) -> None:
        if self._owns_client and self._http is not None:
            await self._http.aclose()

    async def fetch_report(self, mint: str) -> FetchResult:
        return await self._fetch(mint, self._config.report_path)

    async def fetch_summary(self, mint: str) -> FetchResult:
        """Fetch the documented compact report summary."""
        return await self._fetch(mint, self._config.summary_path)

    async def _fetch(self, mint: str, endpoint_path: str) -> FetchResult:
        if not mint.strip():
            raise ValueError("mint must not be blank")
        path = endpoint_path.format(mint=quote(mint, safe=""))
        params = {"mint": mint}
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
                    response = await self._client().get(self._url(path))
                    if response.status_code == 429 or response.status_code >= 500:
                        raise RetryableStatus(response.status_code, response.content,
                                              parse_retry_after(response.headers.get("Retry-After")))
                    return _result(path, params, response.status_code, response.content, None)
        except RetryableStatus as exc:
            return _result(path, params, exc.status_code, exc.body, None)
        except httpx.TimeoutException:
            return _result(path, params, None, b"", "timeout")
        except httpx.TransportError as exc:
            return _result(path, params, None, b"", type(exc).__name__)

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
            headers = {"Accept": "application/json", "User-Agent": "meme-coin-intelligence/0.1"}
            if self._config.api_key:
                headers["Authorization"] = self._config.api_key
            self._http = httpx.AsyncClient(timeout=httpx.Timeout(self._config.timeout_seconds),
                                           verify=True, follow_redirects=False, headers=headers)
        return self._http

    def _url(self, path: str) -> str:
        return self._config.base_url.rstrip("/") + "/" + path.lstrip("/")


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
