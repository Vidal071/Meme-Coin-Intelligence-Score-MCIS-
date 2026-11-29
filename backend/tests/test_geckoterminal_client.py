"""GeckoTerminal OHLCV client behavior with mocked HTTP transport."""

import httpx
import pytest
import respx

from meme_coin_intelligence.collectors.geckoterminal import (
    GeckoTerminalClient,
    GeckoTerminalConfig,
)
from meme_coin_intelligence.core.config import Settings


def _config(**overrides: object) -> GeckoTerminalConfig:
    values: dict[str, object] = {
        "base_url": "https://api.geckoterminal.com/api/v2",
        "rate_limit_per_minute": 1000,
        "candle_limit": 15,
        "timeout_seconds": 1,
        "max_retry": 1,
        "retry_initial_seconds": 0,
        "retry_jitter_seconds": 0,
        "retry_max_backoff_seconds": 1,
    }
    values.update(overrides)
    return GeckoTerminalConfig(**values)  # type: ignore[arg-type]


def test_geckoterminal_settings_are_capped_and_disabled_by_default(monkeypatch) -> None:
    for name in Settings.model_fields:
        if name.startswith("geckoterminal_"):
            monkeypatch.delenv(name.upper(), raising=False)
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://meme:secret@localhost:5433/meme_intel_test",
        env="test",
    )
    assert settings.geckoterminal_base_url == "https://api.geckoterminal.com/api/v2"
    assert settings.geckoterminal_rate_limit_per_minute == 5
    assert settings.geckoterminal_scan_enabled is False
    assert settings.geckoterminal_max_tokens_per_run == 5
    assert settings.geckoterminal_candle_limit == 15


async def test_fetch_minute_ohlcv_pins_version_and_selects_token_in_usd() -> None:
    url = (
        "https://api.geckoterminal.com/api/v2/networks/solana/pools/Pool123/"
        "ohlcv/minute?aggregate=1&limit=15&currency=usd&token=Mint456"
        "&include_empty_intervals=false"
    )
    async with respx.mock:
        route = respx.get(url).mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "ohlcv_list": [[123, 1.0, 2.0, 0.5, 1.5, 10.0]]
                        }
                    }
                },
            )
        )
        async with httpx.AsyncClient() as http:
            result = await GeckoTerminalClient(_config(), http).fetch_minute_ohlcv(
                "Pool123", "Mint456"
            )
    assert route.called and result.http_status == 200
    assert result.parsed["data"]["attributes"]["ohlcv_list"][0][4] == 1.5
    request = route.calls[0].request
    assert request.headers["accept"] == "application/json;version=20230203"
    assert result.request_params["mint"] == "Mint456"


async def test_retries_rate_limit_with_retry_after() -> None:
    calls = 0
    delays: list[float | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return (
            httpx.Response(429, headers={"Retry-After": "3"}, content=b"busy")
            if calls == 1
            else httpx.Response(200, json={"data": {"attributes": {"ohlcv_list": []}}})
        )

    async with respx.mock:
        respx.get(url__startswith="https://api.geckoterminal.com/").mock(side_effect=handler)
        async with httpx.AsyncClient() as http:
            client = GeckoTerminalClient(
                _config(),
                http,
                delay_for=lambda *, attempt, retry_after: delays.append(retry_after) or 0,
            )
            result = await client.fetch_minute_ohlcv("Pool123", "Mint456")
    assert calls == 2 and delays == [3] and result.http_status == 200


async def test_blank_pool_or_mint_is_rejected() -> None:
    with pytest.raises(ValueError):
        await GeckoTerminalClient(_config()).fetch_minute_ohlcv(" ", "mint")
