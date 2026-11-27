"""RugCheck client behavior with mocked HTTP transport."""

import httpx
import pytest
import respx

from meme_coin_intelligence.collectors.rugcheck import RugCheckClient, RugCheckConfig
from meme_coin_intelligence.core.config import Settings


def _config(**overrides: object) -> RugCheckConfig:
    values: dict[str, object] = {
        "base_url": "https://api.rugcheck.xyz", "report_path": "/v1/tokens/{mint}/report",
        "summary_path": "/v1/tokens/{mint}/report/summary",
        "rate_limit_per_minute": 1000, "api_key": "", "timeout_seconds": 1,
        "max_retry": 1, "retry_initial_seconds": 0, "retry_jitter_seconds": 0,
        "retry_max_backoff_seconds": 1,
    }
    values.update(overrides)
    return RugCheckConfig(**values)  # type: ignore[arg-type]


def test_rugcheck_settings_defaults() -> None:
    settings = Settings(database_url="postgresql+psycopg://meme:secret@localhost:5433/meme_intel_test",
                        env="test")
    assert settings.rugcheck_base_url == "https://api.rugcheck.xyz"
    assert settings.rugcheck_report_path == "/v1/tokens/{mint}/report"
    assert settings.rugcheck_summary_path == "/v1/tokens/{mint}/report/summary"
    assert settings.rugcheck_rate_limit_per_minute == 30


async def test_fetch_report_returns_raw_json() -> None:
    url = "https://api.rugcheck.xyz/v1/tokens/Mint123/report"
    async with respx.mock:
        route = respx.get(url).mock(return_value=httpx.Response(
            200, json={"score": 123, "risks": [{"name": "example", "level": "danger"}]}
        ))
        async with httpx.AsyncClient() as http:
            result = await RugCheckClient(_config(), http).fetch_report("Mint123")
    assert route.called and result.http_status == 200
    assert result.parsed["score"] == 123
    assert result.parsed["risks"][0]["level"] == "danger"
    assert result.request_params == {"mint": "Mint123"}


async def test_fetch_summary_uses_documented_summary_endpoint() -> None:
    url = "https://api.rugcheck.xyz/v1/tokens/Mint123/report/summary"
    async with respx.mock:
        route = respx.get(url).mock(return_value=httpx.Response(
            200, json={"score": 123, "score_normalised": 42, "lpLockedPct": 12.5, "risks": []}
        ))
        async with httpx.AsyncClient() as http:
            result = await RugCheckClient(_config(), http).fetch_summary("Mint123")
    assert route.called and result.http_status == 200
    assert result.parsed["score_normalised"] == 42


async def test_retries_429_and_uses_retry_after() -> None:
    calls = 0
    delays: list[float | None] = []
    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return (httpx.Response(429, headers={"Retry-After": "4"}, content=b"busy")
                if calls == 1 else httpx.Response(200, json={"score": 1}))
    async with respx.mock:
        respx.get("https://api.rugcheck.xyz/v1/tokens/Mint123/report").mock(side_effect=handler)
        async with httpx.AsyncClient() as http:
            client = RugCheckClient(_config(), http,
                delay_for=lambda *, attempt, retry_after: delays.append(retry_after) or 0)
            result = await client.fetch_report("Mint123")
    assert calls == 2 and delays == [4] and result.http_status == 200


async def test_blank_mint_is_rejected() -> None:
    with pytest.raises(ValueError):
        await RugCheckClient(_config()).fetch_report("  ")


def test_rugcheck_summary_normalizer_whitelists_and_preserves_missing_values() -> None:
    from meme_coin_intelligence.collectors.pipeline import normalize_rugcheck_summary

    normalized = normalize_rugcheck_summary({
        "score": 12,
        "score_normalised": 7,
        "lpLockedPct": 20.5,
        "risks": [{"name": "example", "level": "danger", "score": 4, "value": "x",
                   "description": "provider text", "extra": "ignored"}],
        "mintAuthority": "unknown",
    })
    assert normalized == {
        "provider_score_raw": 12,
        "provider_score_normalised": 7,
        "lp_locked_pct": "20.5",
        "token_program": None,
        "token_type": None,
        "provider_error": None,
        "risks": [{"description": "provider text", "level": "danger", "name": "example",
                   "score": 4, "value": "x"}],
    }
