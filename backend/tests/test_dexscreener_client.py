"""DEX Screener client behavior with a mocked transport."""

from collections.abc import Callable

import httpx
import pytest
import respx

from meme_coin_intelligence.collectors.dexscreener import DexScreenerClient, DexScreenerConfig
from meme_coin_intelligence.collectors.retrying import select_delay
from meme_coin_intelligence.core.config import Settings

_PROFILE = "https://api.dexscreener.com/token-profiles/latest/v1"


def _config(**overrides: object) -> DexScreenerConfig:
    values: dict[str, object] = {
        "base_url": "https://api.dexscreener.com",
        "token_profiles_path": "/token-profiles/latest/v1",
        "tokens_path": "/tokens/v1/{chain_id}/{token_addresses}",
        "profile_rate_limit_per_minute": 1000,
        "tokens_rate_limit_per_minute": 1000,
        "token_batch_size": 30,
        "timeout_seconds": 1,
        "max_retry": 1,
        "retry_initial_seconds": 0.5,
        "retry_jitter_seconds": 0.5,
        "retry_max_backoff_seconds": 30,
    }
    values.update(overrides)
    return DexScreenerConfig(**values)  # type: ignore[arg-type]


def test_documented_limits_live_in_settings() -> None:
    settings = Settings(
        database_url="postgresql+psycopg://meme:secret@127.0.0.1:5433/meme_intel_test",
        env="test",
    )
    assert settings.dexscreener_base_url == "https://api.dexscreener.com"
    assert settings.dexscreener_token_profiles_path == "/token-profiles/latest/v1"
    assert settings.dexscreener_tokens_path == "/tokens/v1/{chain_id}/{token_addresses}"
    assert settings.dexscreener_profile_rate_limit_per_minute == 60
    assert settings.dexscreener_tokens_rate_limit_per_minute == 300
    assert settings.dexscreener_token_batch_size == 30


def test_retry_after_overrides_backoff_and_backoff_grows() -> None:
    assert select_delay(
        attempt=1,
        retry_after=7,
        initial_seconds=0.5,
        jitter_seconds=0.5,
        max_backoff_seconds=30,
    ) == 7
    first = select_delay(
        attempt=1,
        retry_after=None,
        initial_seconds=1,
        jitter_seconds=0,
        max_backoff_seconds=30,
    )
    second = select_delay(
        attempt=2,
        retry_after=None,
        initial_seconds=1,
        jitter_seconds=0,
        max_backoff_seconds=30,
    )
    assert first == 1
    assert second == 2


async def test_timeout_is_retried_then_succeeds() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(200, json=[])

    result, seen = await _fetch(handler, max_retry=1)
    assert seen == 2
    assert result.parsed == []
    assert result.transport_error is None


async def test_retry_after_is_used_for_429() -> None:
    delays: list[float | None] = []

    def delay(*, attempt: int, retry_after: float | None) -> float:
        delays.append(retry_after)
        return 0

    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(429, headers={"Retry-After": "7"}, content=b"busy")
        return httpx.Response(200, json=[])

    result, seen = await _fetch(handler, max_retry=1, delay_for=delay)
    assert seen == 2
    assert delays == [7]
    assert result.http_status == 200


async def test_server_error_is_retried() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(503, content=b"unavailable")
        return httpx.Response(200, json={"chainId": "solana", "tokenAddress": "kept"})

    result, seen = await _fetch(handler, max_retry=1)
    assert seen == 2
    assert result.parsed == {"chainId": "solana", "tokenAddress": "kept"}


async def test_malformed_json_is_not_retried() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(200, content=b"not-json")

    result, seen = await _fetch(handler, max_retry=2)
    assert seen == 1
    assert result.parse_error == "JSONDecodeError"
    assert result.http_status == 200


async def test_empty_profile_list_is_a_valid_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    result, seen = await _fetch(handler, max_retry=2)
    assert seen == 1
    assert result.parsed == []
    assert result.parse_error is None


async def test_retry_exhausted_returns_the_last_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    result, seen = await _fetch(handler, max_retry=2)
    assert seen == 3
    assert result.transport_error == "timeout"
    assert result.http_status is None


async def test_client_refuses_a_batch_above_the_configured_maximum() -> None:
    client = DexScreenerClient(_config(token_batch_size=30))
    with pytest.raises(ValueError):
        await client.fetch_token_pairs("solana", ["address"] * 31)


async def _fetch(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    max_retry: int,
    delay_for: Callable[..., float] | None = None,
) -> tuple[object, int]:
    calls = {"count": 0}

    def counting(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return handler(request)

    async with respx.mock:
        respx.get(_PROFILE).mock(side_effect=counting)
        async with httpx.AsyncClient(verify=True) as http:
            client = DexScreenerClient(
                _config(max_retry=max_retry),
                http,
                delay_for=delay_for or (lambda **_: 0),
            )
            result = await client.fetch_latest_token_profiles()
    return result, calls["count"]
