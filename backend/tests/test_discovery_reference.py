"""Independent discovery sampling and denominator invariants."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from tests.solana_keys import address_for

from meme_coin_intelligence.analytics.discovery_reference import (
    parse_reference_page,
    summarize_coverage,
)
from meme_coin_intelligence.collectors.geckoterminal import (
    GeckoTerminalClient,
    GeckoTerminalConfig,
)

ADDRESS_1 = address_for(1)
ADDRESS_2 = address_for(2)

NOW = datetime(2026, 12, 4, tzinfo=UTC)


def test_sample_coverage_retains_unmatched_and_uses_first_available_time() -> None:
    result = summarize_coverage(
        [(ADDRESS_1, NOW), (ADDRESS_2, NOW)],
        {ADDRESS_1: NOW + timedelta(seconds=180)},
    )
    assert result["reference_pairs"] == 2
    assert result["missing_pairs"] == 1
    assert result["coverage_pct"] == 50
    assert result["within_2m_pct"] == 0
    assert result["within_5m_pct"] == 50
    assert summarize_coverage([], {})["coverage_pct"] is None


def test_reference_page_rejects_invalid_resource_instead_of_shrinking_denominator() -> None:
    with pytest.raises(ValueError, match="invalid Solana pool address"):
        parse_reference_page({"data": [{"attributes": {"address": "not-base58!"}}]})
    parsed = parse_reference_page({"data": [{"attributes": {
        "address": ADDRESS_1, "pool_created_at": "2026-12-04T00:00:00Z",
    }}]})
    assert parsed[0].address == ADDRESS_1
    assert parsed[0].created_at == NOW.replace(hour=0)
    with pytest.raises(ValueError, match="timezone"):
        parse_reference_page({"data": [{"attributes": {
            "address": ADDRESS_1, "pool_created_at": "2026-12-04T00:00:00",
        }}]})


async def test_new_pools_client_uses_documented_endpoint_page_and_version() -> None:
    config = GeckoTerminalConfig(
        base_url="https://api.geckoterminal.com/api/v2",
        rate_limit_per_minute=10, candle_limit=15, timeout_seconds=1,
        max_retry=0, retry_initial_seconds=0,
        retry_jitter_seconds=0, retry_max_backoff_seconds=1,
    )
    async with respx.mock:
        route = respx.get(
            "https://api.geckoterminal.com/api/v2/networks/solana/new_pools?page=2"
        ).mock(return_value=httpx.Response(200, json={"data": []}))
        async with httpx.AsyncClient() as http:
            result = await GeckoTerminalClient(config, http).fetch_new_pools(2)
    assert route.called and result.http_status == 200
    assert route.calls[0].request.headers["accept"] == "application/json;version=20230203"
    assert result.request_params == {"page": 2}
    with pytest.raises(ValueError):
        await GeckoTerminalClient(config).fetch_new_pools(11)


async def test_reference_worker_persists_json_decimals_and_failed_page(
    test_settings, monkeypatch,
) -> None:
    import json
    from decimal import Decimal

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from meme_coin_intelligence.collectors.source import FetchResult
    from meme_coin_intelligence.db.models import DiscoveryReferencePoll, DiscoveryReferencePool
    from meme_coin_intelligence.db.session import create_db_engine
    from meme_coin_intelligence.worker import discovery_reference as worker

    raw = json.dumps({"data": [{"attributes": {
        "address": ADDRESS_1, "pool_created_at": "2026-12-04T00:00:00Z",
        "reserve_in_usd": 1.23456789012345,
    }}]}).encode()

    class Source:
        async def fetch_new_pools(self, page):
            if page == 1:
                return FetchResult("/networks/solana/new_pools", {"page": page},
                                   200, raw, json.loads(raw, parse_float=Decimal), None, None)
            return FetchResult("/networks/solana/new_pools", {"page": page},
                               429, b"busy", None, "JSONDecodeError", None)

        async def aclose(self):
            pass

    monkeypatch.setattr(worker, "GeckoTerminalClient", lambda config: Source())
    settings = test_settings.model_copy(update={"discovery_reference_pages": 2})
    engine = create_db_engine(settings.database_url)
    try:
        before = datetime.now(UTC)
        await worker.sample_reference(engine, settings)
        with Session(engine) as session:
            polls = session.execute(select(DiscoveryReferencePoll).where(
                DiscoveryReferencePoll.observed_at >= before
            ).order_by(DiscoveryReferencePoll.observed_at)).scalars().all()
            assert [poll.status for poll in polls] == ["success", "failed"]
            assert polls[0].payload["data"][0]["attributes"]["reserve_in_usd"] is not None
            addresses = session.execute(select(DiscoveryReferencePool.pair_address).where(
                DiscoveryReferencePool.poll_id == polls[0].id
            )).scalars().all()
            assert addresses == [ADDRESS_1]
    finally:
        engine.dispose()
