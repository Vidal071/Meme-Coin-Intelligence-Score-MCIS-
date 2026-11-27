"""Helius read client behavior with mocked transport."""

import json

import httpx
import pytest
import respx

from meme_coin_intelligence.collectors.helius import HeliusClient, HeliusConfig
from meme_coin_intelligence.core.config import Settings


def _config(**overrides: object) -> HeliusConfig:
    values: dict[str, object] = {
        "base_url": "https://mainnet.helius-rpc.com", "api_key": "test-key",
        "das_rate_limit_per_second": 1, "page_size": 1000, "timeout_seconds": 1,
        "max_retry": 1, "retry_initial_seconds": 0, "retry_jitter_seconds": 0,
        "retry_max_backoff_seconds": 1,
    }
    values.update(overrides)
    return HeliusConfig(**values)  # type: ignore[arg-type]


def test_helius_settings_use_conservative_das_values() -> None:
    settings = Settings(database_url="postgresql+psycopg://meme:secret@localhost:5433/meme_intel_test",
                        env="test")
    assert settings.helius_base_url == "https://mainnet.helius-rpc.com"
    assert settings.helius_das_rate_limit_per_second == 1
    assert settings.helius_token_accounts_page_size == 1000
    assert settings.helius_max_token_accounts_pages == 20


async def test_get_token_accounts_sends_page_and_keeps_key_out_of_fetch_metadata() -> None:
    url = "https://mainnet.helius-rpc.com/?api-key=test-key"
    async with respx.mock:
        route = respx.post(url).mock(return_value=httpx.Response(200, json={
            "jsonrpc": "2.0", "result": {
                "total": 2001, "limit": 1000, "page": 2,
                "token_accounts": [{"address": "acct", "mint": "mint", "owner": "wallet",
                                    "amount": 12}],
            },
        }))
        async with httpx.AsyncClient() as http:
            result = await HeliusClient(_config(), http).fetch_token_accounts("mint", page=2)
    request = route.calls[0].request
    assert request.read()
    assert request.url.params["api-key"] == "test-key"
    assert result.parsed["result"]["page"] == 2
    assert result.request_params == {
        "method": "getTokenAccounts", "mint": "mint", "page": 2, "limit": 1000
    }
    assert "test-key" not in str(result.request_params)


async def test_get_account_info_uses_finalized_json_parsed_without_leaking_key() -> None:
    url = "https://mainnet.helius-rpc.com/?api-key=test-key"
    async with respx.mock:
        route = respx.post(url).mock(return_value=httpx.Response(200, json={
            "jsonrpc": "2.0", "result": {"context": {"slot": 123}, "value": None}
        }))
        async with httpx.AsyncClient() as http:
            result = await HeliusClient(_config(), http).fetch_mint_account("mint-address")
    request = route.calls[0].request
    payload = json.loads(request.content)
    assert payload["method"] == "getAccountInfo"
    assert payload["params"] == [
        "mint-address", {"encoding": "jsonParsed", "commitment": "finalized"}
    ]
    assert request.url.params["api-key"] == "test-key"
    assert result.request_params["method"] == "getAccountInfo"
    assert "test-key" not in str(result.request_params)


async def test_requires_key_and_page_starts_at_one() -> None:
    with pytest.raises(RuntimeError):
        await HeliusClient(_config(api_key="")).fetch_token_accounts("mint")
    with pytest.raises(ValueError):
        await HeliusClient(_config()).fetch_token_accounts("mint", page=0)


async def test_json_rpc_errors_are_not_treated_as_successful_data() -> None:
    async with respx.mock:
        respx.post("https://mainnet.helius-rpc.com/?api-key=test-key").mock(
            return_value=httpx.Response(200, json={"jsonrpc": "2.0", "error": {"code": -1}})
        )
        async with httpx.AsyncClient() as http:
            result = await HeliusClient(_config(), http).fetch_token_accounts("mint")
    assert result.parse_error == "JSONRPCError"
