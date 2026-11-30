"""Profile selection, batching, and idempotent collection."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import respx
from sqlalchemy import Text, cast, func, select
from sqlalchemy.orm import Session
from tests.solana_keys import address_for

from meme_coin_intelligence.collectors.addresses import is_valid_solana_address
from meme_coin_intelligence.collectors.dexscreener import DexScreenerClient, DexScreenerConfig
from meme_coin_intelligence.collectors.labels import DEXSCREENER_OBSERVATION_LABEL
from meme_coin_intelligence.collectors.pipeline import collect_observed_profiles
from meme_coin_intelligence.collectors.rate_limit import SlidingWindowLimiter
from meme_coin_intelligence.collectors.source import FetchResult
from meme_coin_intelligence.core.config import Settings
from meme_coin_intelligence.db.models import (
    CollectionRun,
    DataQualityFlag,
    Pair,
    RawPayload,
    SnapshotMetric,
    Token,
    TokenRole,
    TokenSnapshot,
)
from meme_coin_intelligence.db.session import create_db_engine
from meme_coin_intelligence.repositories.collection_store import (
    SqlCollectionStore,
    StoredResponse,
)

_BASE = "https://api.dexscreener.com"
_PROFILE = _BASE + "/token-profiles/latest/v1"
_WHEN = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


def test_documented_solana_addresses_and_rejects_whitespace() -> None:
    documented = (
        "So11111111111111111111111111111111111111112",
        "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
    )
    for value in documented:
        assert is_valid_solana_address(value)
    assert is_valid_solana_address(address_for(1))
    assert not is_valid_solana_address(f" {documented[0]}")
    assert not is_valid_solana_address(f"{documented[0]} ")
    assert not is_valid_solana_address("not an address")
    assert not is_valid_solana_address("0xabc")


def test_observation_label_does_not_claim_every_new_token() -> None:
    assert DEXSCREENER_OBSERVATION_LABEL == "token teramati dari feed DEX Screener"
    assert "semua token baru" not in DEXSCREENER_OBSERVATION_LABEL


async def test_rate_limiter_waits_when_the_configured_budget_is_spent() -> None:
    clock = _Clock()
    limiter = SlidingWindowLimiter(1, period_seconds=60, clock=clock, sleep=clock.sleep)
    await limiter.acquire()
    await limiter.acquire()
    assert clock.slept == [60]


async def test_non_solana_invalid_whitespace_and_duplicate_are_skipped() -> None:
    valid = address_for(1)
    profiles = [
        {"chainId": "ethereum", "tokenAddress": "0xabc"},
        {"chainId": "solana", "tokenAddress": f" {valid}"},
        {"chainId": "solana", "tokenAddress": "not-base58"},
        {"chainId": "solana", "tokenAddress": valid},
        {"chainId": "solana", "tokenAddress": valid},
    ]
    store = MemoryStore()
    async with respx.mock:
        respx.get(_PROFILE).mock(return_value=httpx.Response(200, json=profiles))
        pair_route = respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(
            return_value=httpx.Response(200, json=[])
        )
        summary = await _collect(store, batch_size=30)
    assert pair_route.call_count == 1
    assert summary.candidates == 5
    assert summary.succeeded == 0
    assert summary.skipped == 5
    assert summary.failed == 0
    assert summary.status == "success"
    assert summary.candidates == summary.succeeded + summary.skipped + summary.failed
    assert summary.label == DEXSCREENER_OBSERVATION_LABEL
    reasons = [note["reason"] for note in store.notes]
    assert reasons == [
        "non_solana_chain",
        "invalid_solana_address",
        "invalid_solana_address",
        "duplicate_address",
        "no_pairs_returned",
    ]


async def test_primary_pair_uses_highest_known_base_liquidity() -> None:
    token = address_for(41)
    quote = address_for(42)
    low = address_for(43)
    high = address_for(44)
    quote_side = address_for(45)
    profiles = [{"chainId": "solana", "tokenAddress": token}]
    pairs = [
        _pair_payload(low, token, quote, 1),
        _pair_payload(quote_side, quote, token, 1_000_000),
        _pair_payload(high, token, quote, 50),
    ]
    store = MemoryStore()
    async with respx.mock:
        respx.get(_PROFILE).mock(return_value=httpx.Response(200, json=profiles))
        respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(
            return_value=httpx.Response(200, json=pairs)
        )
        summary = await _collect(store, batch_size=30)
    assert summary.status == "success"
    assert store.primary == [
        {
            "collection_id": summary.collection_id,
            "status": "selected",
            "reason": "highest_base_liquidity",
            "pair_address": high,
            "rule": "base_liquidity_v2",
            "field": "primary_pair",
        },
        {
            "collection_id": summary.collection_id,
            "status": "selected",
            "reason": "highest_base_liquidity",
            "pair_address": high,
            "rule": "base_liquidity_v1",
            "field": "primary_pair_v1",
        },
    ]


def _pair_payload(pair: str, base: str, quote: str, liquidity: int) -> dict[str, object]:
    return {
        "chainId": "solana",
        "dexId": "raydium",
        "pairAddress": pair,
        "baseToken": {"address": base},
        "quoteToken": {"address": quote},
        "priceUsd": "1",
        "liquidity": {"usd": liquidity},
    }


async def test_empty_profile_response_does_not_request_pairs() -> None:
    store = MemoryStore()
    async with respx.mock:
        respx.get(_PROFILE).mock(return_value=httpx.Response(200, json=[]))
        pair_route = respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(
            return_value=httpx.Response(200, json=[])
        )
        summary = await _collect(store, batch_size=30)
    assert pair_route.call_count == 0
    assert summary.status == "success"
    assert summary.candidates == 0
    assert store.events == ["save_response"]


async def test_maximum_batch_and_remainder_follow_configured_size() -> None:
    addresses = [address_for(index) for index in range(31)]
    profiles = [{"chainId": "solana", "tokenAddress": item} for item in addresses]
    store = MemoryStore()
    async with respx.mock:
        respx.get(_PROFILE).mock(return_value=httpx.Response(200, json=profiles))
        pair_route = respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(
            return_value=httpx.Response(200, json=[])
        )
        summary = await _collect(store, batch_size=30)
    assert summary.succeeded == 0
    assert summary.skipped == 31
    assert summary.failed == 0
    assert summary.status == "success"
    assert summary.candidates == summary.succeeded + summary.skipped + summary.failed
    assert all(note["reason"] == "no_pairs_returned" for note in store.notes)
    assert pair_route.call_count == 2
    first = pair_route.calls[0].request.url.path.rsplit("/", 1)[-1]
    second = pair_route.calls[1].request.url.path.rsplit("/", 1)[-1]
    assert len(first.split(",")) == 30
    assert len(second.split(",")) == 1


async def test_malformed_profile_json_is_stored_before_normalization() -> None:
    store = MemoryStore()
    async with respx.mock:
        respx.get(_PROFILE).mock(return_value=httpx.Response(200, content=b"not-json"))
        summary = await _collect(store, batch_size=30)
    assert summary.status == "failed"
    assert store.events == ["save_response"]
    assert store.payloads[0]["parse_error"] == "JSONDecodeError"


async def test_collection_rerun_does_not_duplicate_rows(test_settings: Settings) -> None:
    token = address_for(7)
    quote = address_for(8)
    pair = address_for(9)
    profiles = [{"chainId": "solana", "tokenAddress": token}]
    pairs = [
        {
            "chainId": "solana",
            "dexId": "raydium",
            "pairAddress": pair,
            "baseToken": {"address": token, "name": "Observed", "symbol": "OBS"},
            "quoteToken": {"address": quote, "name": "Quote", "symbol": "Q"},
            "priceUsd": "-1",
            "liquidity": {"usd": None},
        }
    ]
    engine = create_db_engine(test_settings.database_url)
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection)
    store = SqlCollectionStore(session)
    collection_id = uuid.uuid4()
    payloads_before = _count(session, RawPayload)
    tokens_before = _count(session, Token)
    snapshots_before = _count(session, TokenSnapshot)
    try:
        async with respx.mock:
            respx.get(_PROFILE).mock(return_value=httpx.Response(200, json=profiles))
            respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(
                return_value=httpx.Response(200, json=pairs)
            )
            first = await _collect(store, batch_size=30, collection_id=collection_id)
            second = await _collect(store, batch_size=30, collection_id=collection_id)
        assert first.status == "success"
        assert second.collection_id == first.collection_id
        assert _count(session, RawPayload) - payloads_before == 2
        assert _count(session, Token) - tokens_before == 2
        assert _count(session, TokenSnapshot) - snapshots_before == 1
        stored = session.execute(
            select(TokenSnapshot.price, TokenSnapshot.liquidity, TokenSnapshot.available_at,
                   TokenSnapshot.captured_at).where(
                TokenSnapshot.collection_id == collection_id
            )
        ).one()
        assert stored.price == -1 or str(stored.price) == "-1"
        assert stored.liquidity is None
        assert stored.available_at == stored.captured_at
        traced = session.execute(
            select(RawPayload.endpoint, RawPayload.http_status, RawPayload.payload_hash)
            .join(TokenSnapshot, TokenSnapshot.raw_payload_id == RawPayload.id)
            .where(TokenSnapshot.collection_id == collection_id)
        ).one()
        assert traced.http_status == 200
        assert traced.endpoint.startswith("/tokens/v1/")
        assert traced.payload_hash
        primary = session.execute(
            select(DataQualityFlag.flag_code, DataQualityFlag.details)
            .join(TokenSnapshot, TokenSnapshot.id == DataQualityFlag.snapshot_id)
            .where(
                TokenSnapshot.collection_id == collection_id,
                DataQualityFlag.field == "primary_pair",
            )
        ).one()
        assert primary.flag_code == "primary_selected"
        assert primary.details["reason"] == "sole_base_pair"
        assert primary.details["rule"] == "base_liquidity_v2"
        audit = session.execute(
            select(DataQualityFlag.flag_code, DataQualityFlag.details)
            .join(TokenSnapshot, TokenSnapshot.id == DataQualityFlag.snapshot_id)
            .where(
                TokenSnapshot.collection_id == collection_id,
                DataQualityFlag.field == "primary_pair_v1",
            )
        ).one()
        assert audit.flag_code == "primary_unresolved"
        assert audit.details["reason"] == "liquidity_unknown"
        assert audit.details["rule"] == "base_liquidity_v1"
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()


async def test_young_pumpfun_pair_keeps_metrics_and_reconciles_counters(
    test_settings: Settings,
) -> None:
    token = address_for(71)
    missing = address_for(72)
    quote = address_for(73)
    pair = address_for(74)
    created = _WHEN - timedelta(minutes=10)
    created_ms = int(created.timestamp()) * 1000
    profiles = [
        {"chainId": "solana", "tokenAddress": token},
        {"chainId": "solana", "tokenAddress": missing},
    ]
    pairs = [
        {
            "chainId": "solana",
            "dexId": "pumpfun",
            "pairAddress": pair,
            "baseToken": {"address": token},
            "quoteToken": {"address": quote},
            "priceUsd": "0.25",
            "volume": {"m5": "12.5"},
            "pairCreatedAt": created_ms,
        }
    ]
    engine = create_db_engine(test_settings.database_url)
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection)
    store = SqlCollectionStore(session)
    try:
        async with respx.mock:
            respx.get(_PROFILE).mock(return_value=httpx.Response(200, json=profiles))
            respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(
                return_value=httpx.Response(200, json=pairs)
            )
            summary = await _collect(store, batch_size=30)
        assert summary.candidates == 2
        assert summary.succeeded == 1
        assert summary.skipped == 1
        assert summary.failed == 0
        assert summary.status == "success"
        assert summary.candidates == summary.succeeded + summary.skipped + summary.failed
        run = session.get(CollectionRun, summary.collection_id)
        notes = json.loads(run.error_summary or "")["notes"]
        assert any(note["reason"] == "no_pairs_returned" for note in notes)
        stored = session.execute(
            select(TokenSnapshot, Pair.pair_type, SnapshotMetric.volume)
            .join(Pair, Pair.id == TokenSnapshot.pair_id)
            .join(SnapshotMetric, SnapshotMetric.snapshot_id == TokenSnapshot.id)
            .where(TokenSnapshot.collection_id == summary.collection_id)
        ).one()
        assert stored.pair_type == "bonding_curve"
        assert stored.volume == Decimal("12.5")
        assert stored.TokenSnapshot.price == Decimal("0.25")
        assert stored.TokenSnapshot.liquidity is None
        assert stored.TokenSnapshot.pair_created_at == created
        windows = set(
            session.execute(
                select(DataQualityFlag.field).where(
                    DataQualityFlag.snapshot_id == stored.TokenSnapshot.id,
                    DataQualityFlag.flag_code == "window_exceeds_pair_age",
                )
            ).scalars()
        )
        assert windows == {"1h", "6h", "24h"}
        quote_flag = session.scalar(
            select(DataQualityFlag.flag_code).where(
                DataQualityFlag.snapshot_id == stored.TokenSnapshot.id,
                DataQualityFlag.field == "quote_address",
            )
        )
        assert quote_flag == "uncommon_quote_asset"
        roles = dict(session.execute(select(Token.address, TokenRole.role).join(TokenRole)).all())
        assert roles[token] == "base"
        assert roles[quote] == "quote"
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()


def test_original_json_numbers_are_stored_without_float_rounding(test_settings: Settings) -> None:
    body = b'{"n":9007199254740993,"price":-1.5,"missing":null}'
    fetched = FetchResult(
        endpoint="/tokens/v1/solana/example",
        request_params={"chain_id": "solana", "token_addresses": ["example"]},
        http_status=200,
        raw_body=body,
        parsed=json.loads(body, parse_float=Decimal),
        parse_error=None,
        transport_error=None,
    )
    engine = create_db_engine(test_settings.database_url)
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection)
    store = SqlCollectionStore(session)
    collection_id = uuid.uuid4()
    try:
        store.begin_run(collection_id, _WHEN)
        stored = store.save_response(collection_id, fetched, _WHEN)
        document = session.execute(
            select(cast(RawPayload.payload, Text)).where(RawPayload.id == stored.raw_payload_id)
        ).scalar_one()
        assert "9007199254740993" in document
        assert "-1.5" in document
        assert "null" in document
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()


async def test_helius_holder_pages_are_saved_and_aggregated_by_wallet() -> None:
    token, quote, pair = address_for(731), address_for(732), address_for(733)
    store = MemoryStore()
    holder = _FakeHolderSource([
        _holder_page(1, 3, [
            {"address": "acct-a1", "owner": "wallet-a", "amount": 40},
            {"address": "acct-a2", "owner": "wallet-a", "amount": 20},
        ]),
        _holder_page(2, 3, [
            {"address": "acct-b1", "owner": "wallet-b", "amount": 40},
        ]),
    ])
    async with respx.mock:
        respx.get(_PROFILE).mock(return_value=httpx.Response(
            200, json=[{"chainId": "solana", "tokenAddress": token}]
        ))
        respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(return_value=httpx.Response(
            200, json=[_pair_payload(pair, token, quote, 10000)]
        ))
        summary = await _collect(
            store, batch_size=30, holder_source=holder, holder_limit=1, holder_max_pages=2
        )
    assert summary.holder_candidates == 1 and summary.holder_succeeded == 1
    assert summary.holder_failed == 0 and summary.holder_incomplete == 0
    assert holder.requested == [(token, 1), (token, 2)]
    evidence = store.security_evidence[0]
    assert evidence[0:2] == (token, "helius")
    assert evidence[2]["holder_scan"]["unique_owner_count"] == 2
    assert evidence[2]["holder_scan"]["top10_holder_pct"] == "100"
    assert "LP, burn" in evidence[2]["holder_scan"]["scope_note"]
    assert sum(item["source"] == "helius" for item in store.payloads) == 2


async def test_helius_capped_scan_keeps_holder_percentage_unknown() -> None:
    token, quote, pair = address_for(741), address_for(742), address_for(743)
    store = MemoryStore()
    holder = _FakeHolderSource([_holder_page(1, 5, [
        {"address": "acct-a", "owner": "wallet-a", "amount": 100},
    ])])
    async with respx.mock:
        respx.get(_PROFILE).mock(return_value=httpx.Response(
            200, json=[{"chainId": "solana", "tokenAddress": token}]
        ))
        respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(return_value=httpx.Response(
            200, json=[_pair_payload(pair, token, quote, 10000)]
        ))
        summary = await _collect(
            store, batch_size=30, holder_source=holder, holder_limit=1, holder_max_pages=1
        )
    assert summary.holder_incomplete == 1
    assert store.security_evidence[0][2]["holder_scan"]["top10_holder_pct"] is None


async def test_mint_authorities_are_saved_as_separate_read_only_evidence() -> None:
    token, quote, pair = address_for(751), address_for(752), address_for(753)
    store = MemoryStore()
    authority = _FakeAuthoritySource(
        FetchResult(
            endpoint="/",
            request_params={"method": "getAccountInfo", "mint": token},
            http_status=200,
            raw_body=b"{}",
            parsed={"result": {"context": {"slot": 12}, "value": {
                "owner": "token-program-id",
                "data": {"program": "spl-token", "parsed": {"type": "mint", "info": {
                    "mintAuthority": None, "freezeAuthority": "authority-address"
                }}}},
            }},
            parse_error=None,
            transport_error=None,
        )
    )
    async with respx.mock:
        respx.get(_PROFILE).mock(return_value=httpx.Response(
            200, json=[{"chainId": "solana", "tokenAddress": token}]
        ))
        respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(return_value=httpx.Response(
            200, json=[_pair_payload(pair, token, quote, 10000)]
        ))
        summary = await _collect(
            store, batch_size=30, authority_source=authority, authority_limit=1
        )
    assert summary.authority_candidates == 1 and summary.authority_succeeded == 1
    assert summary.authority_failed == 0
    evidence = store.security_evidence[0]
    assert evidence[0:2] == (token, "solana_rpc")
    assert evidence[2]["mint_authorities"]["mint_authority_revoked"] is True
    assert evidence[2]["mint_authorities"]["freeze_authority_revoked"] is False
    assert store.payloads[-1]["source"] == "helius"


async def test_capped_candle_collection_uses_selected_primary_pair() -> None:
    token, quote, pair = address_for(761), address_for(762), address_for(763)
    store = MemoryStore()
    candles = _FakeCandleSource(
        FetchResult(
            endpoint=f"/networks/solana/pools/{pair}/ohlcv/minute",
            request_params={"pool_address": pair, "mint": token},
            http_status=200,
            raw_body=b"{}",
            parsed={"data": {"attributes": {"ohlcv_list": [
                [60, 1, 2, 0.5, 1.5, 10],
                [120, 1.5, 2, 1, 1.75, 12],
            ]}}},
            parse_error=None,
            transport_error=None,
        )
    )
    async with respx.mock:
        respx.get(_PROFILE).mock(return_value=httpx.Response(
            200, json=[{"chainId": "solana", "tokenAddress": token}]
        ))
        respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(return_value=httpx.Response(
            200, json=[_pair_payload(pair, token, quote, 10000)]
        ))
        summary = await _collect(
            store, batch_size=30, candle_source=candles, candle_limit=1
        )
    assert summary.candle_candidates == 1 and summary.candle_succeeded == 1
    assert summary.candle_failed == 0 and summary.candles_stored == 2
    assert candles.requested == [(pair, token)]
    assert store.candles[0][0:2] == (token, pair)
    assert store.candles[0][2].close == Decimal("1.5")
    assert store.payloads[-1]["source"] == "geckoterminal"


async def test_security_report_is_saved_and_linked_to_observed_token() -> None:
    token = address_for(701)
    quote = address_for(702)
    pair = address_for(703)
    store = MemoryStore()
    security = _FakeSecuritySource(
        FetchResult(
            endpoint=f"/v1/tokens/{token}/report/summary",
            request_params={"mint": token},
            http_status=200,
            raw_body=b'{"score":12}',
            parsed={"score": 12, "score_normalised": 9, "risks": []},
            parse_error=None,
            transport_error=None,
        )
    )
    async with respx.mock:
        respx.get(_PROFILE).mock(return_value=httpx.Response(
            200, json=[{"chainId": "solana", "tokenAddress": token}]
        ))
        respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(return_value=httpx.Response(
            200, json=[_pair_payload(pair, token, quote, 10000)]
        ))
        summary = await _collect(
            store, batch_size=30, security_source=security, security_limit=1
        )
    assert summary.security_candidates == 1
    assert summary.security_succeeded == 1
    assert summary.security_failed == 0
    assert security.requested == [token]
    assert store.security_evidence == [(token, "rugcheck", {
        "rugcheck_summary": {
            "provider_score_raw": 12, "provider_score_normalised": 9,
            "lp_locked_pct": None, "token_program": None, "token_type": None,
            "provider_error": None, "risks": [],
        }
    })]
    assert any(item["source"] == "rugcheck" for item in store.payloads)


async def test_security_provider_exception_does_not_abort_market_collection() -> None:
    token = address_for(721)
    quote = address_for(722)
    pair = address_for(723)
    store = MemoryStore()
    security = _FakeSecuritySource(error=TimeoutError())
    async with respx.mock:
        respx.get(_PROFILE).mock(return_value=httpx.Response(
            200, json=[{"chainId": "solana", "tokenAddress": token}]
        ))
        respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(return_value=httpx.Response(
            200, json=[_pair_payload(pair, token, quote, 10000)]
        ))
        summary = await _collect(
            store, batch_size=30, security_source=security, security_limit=1
        )
    assert summary.succeeded == 1
    assert summary.security_failed == 1
    assert summary.status == "partial_success"
    assert store.security_evidence == []


async def test_invalid_security_payload_is_recorded_but_not_promoted_to_evidence() -> None:
    token = address_for(711)
    quote = address_for(712)
    pair = address_for(713)
    store = MemoryStore()
    security = _FakeSecuritySource(
        FetchResult(
            endpoint=f"/v1/tokens/{token}/report",
            request_params={"mint": token},
            http_status=200,
            raw_body=b'[]',
            parsed=[],
            parse_error=None,
            transport_error=None,
        )
    )
    async with respx.mock:
        respx.get(_PROFILE).mock(return_value=httpx.Response(
            200, json=[{"chainId": "solana", "tokenAddress": token}]
        ))
        respx.get(url__startswith=f"{_BASE}/tokens/v1/").mock(return_value=httpx.Response(
            200, json=[_pair_payload(pair, token, quote, 10000)]
        ))
        summary = await _collect(
            store, batch_size=30, security_source=security, security_limit=1
        )
    assert summary.security_failed == 1
    assert store.security_evidence == []


def _holder_page(page: int, total: int, token_accounts: list[dict]) -> FetchResult:
    return FetchResult(
        endpoint="/",
        request_params={"method": "getTokenAccounts", "page": page},
        http_status=200,
        raw_body=b"{}",
        parsed={"result": {"total": total, "limit": 2, "page": page,
                            "token_accounts": token_accounts}},
        parse_error=None,
        transport_error=None,
    )


class _FakeHolderSource:
    def __init__(self, pages: list[FetchResult]) -> None:
        self.pages = pages
        self.requested: list[tuple[str, int]] = []

    async def fetch_token_accounts(self, mint: str, page: int = 1) -> FetchResult:
        self.requested.append((mint, page))
        return self.pages[page - 1]


class _FakeSecuritySource:
    def __init__(self, result: FetchResult | None = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.requested: list[str] = []

    async def fetch_summary(self, mint: str) -> FetchResult:
        self.requested.append(mint)
        if self.error is not None:
            raise self.error
        if self.result is None:
            raise AssertionError("fake security response not configured")
        return self.result


class _FakeAuthoritySource:
    def __init__(self, result: FetchResult) -> None:
        self.result = result
        self.requested: list[str] = []

    async def fetch_mint_account(self, mint: str) -> FetchResult:
        self.requested.append(mint)
        return self.result


class _FakeCandleSource:
    def __init__(self, result: FetchResult) -> None:
        self.result = result
        self.requested: list[tuple[str, str]] = []

    async def fetch_minute_ohlcv(self, pair_address: str, mint: str) -> FetchResult:
        self.requested.append((pair_address, mint))
        return self.result


async def _collect(
    store, *, batch_size: int, collection_id: uuid.UUID | None = None,
    security_source=None, security_limit: int = 0,
    holder_source=None, holder_limit: int = 0, holder_max_pages: int = 20,
    authority_source=None, authority_limit: int = 0,
    candle_source=None, candle_limit: int = 0,
):
    config = DexScreenerConfig(
        base_url=_BASE,
        token_profiles_path="/token-profiles/latest/v1",
        tokens_path="/tokens/v1/{chain_id}/{token_addresses}",
        profile_rate_limit_per_minute=1000,
        tokens_rate_limit_per_minute=1000,
        token_batch_size=batch_size,
        timeout_seconds=1,
        max_retry=0,
        retry_initial_seconds=0.1,
        retry_jitter_seconds=0,
        retry_max_backoff_seconds=1,
    )
    async with httpx.AsyncClient(verify=True) as http:
        source = DexScreenerClient(config, http, delay_for=lambda **_: 0)
        return await collect_observed_profiles(
            source,
            store,
            batch_size=batch_size,
            collection_id=collection_id,
            clock=lambda: _WHEN,
            security_source=security_source,
            security_limit=security_limit,
            holder_source=holder_source,
            holder_limit=holder_limit,
            holder_max_pages=holder_max_pages,
            authority_source=authority_source,
            authority_limit=authority_limit,
            candle_source=candle_source,
            candle_limit=candle_limit,
        )


def _count(session: Session, model: type) -> int:
    return session.execute(select(func.count()).select_from(model)).scalar_one()


class MemoryStore:
    def __init__(self) -> None:
        self.events: list[str] = []
        self.payloads: list[dict[str, object]] = []
        self.notes: list[dict[str, object]] = []
        self._raw: dict[tuple[str, str], uuid.UUID] = {}
        self._snapshots: set[tuple[str, uuid.UUID]] = set()
        self.primary: list[dict[str, object]] = []
        self.security_evidence: list[tuple[str, str, dict | None]] = []
        self.candles: list[tuple[str, str, object]] = []

    def begin_run(self, collection_id: uuid.UUID, started_at: datetime) -> None:
        return None

    def save_response(
        self, collection_id, fetched, fetched_at, *, source="dexscreener"
    ) -> StoredResponse:
        self.events.append("save_response")
        key = (fetched.endpoint, str(fetched.request_params))
        self.payloads.append(
            {
                "endpoint": fetched.endpoint,
                "parse_error": fetched.parse_error,
                "status": fetched.http_status,
                "source": source,
            }
        )
        if key in self._raw:
            return StoredResponse(self._raw[key], False)
        raw_id = uuid.uuid4()
        self._raw[key] = raw_id
        return StoredResponse(raw_id, True)

    def save_security_evidence(
        self, collection_id, token_address, raw_payload_id, captured_at, *,
        provider, normalized_evidence=None, normalization_version=1,
    ) -> bool:
        self.security_evidence.append((token_address, provider, normalized_evidence))
        return True

    def save_candles(
        self, collection_id, token_address, pair_address, raw_payload_id, observed_at, candles
    ) -> int:
        self.candles.extend((token_address, pair_address, candle) for candle in candles)
        return len(candles)

    def record_primary_decision(
        self, collection_id, observations, decision, field: str = "primary_pair"
    ) -> None:
        self.primary.append(
            {
                "collection_id": collection_id,
                "status": decision.status,
                "reason": decision.reason,
                "pair_address": decision.pair_address,
                "rule": decision.rule,
                "field": field,
            }
        )

    def save_pair(self, collection_id, raw_payload_id, observation, captured_at) -> bool:
        self.events.append("save_pair")
        key = (observation.pair_address, collection_id)
        if key in self._snapshots:
            return False
        self._snapshots.add(key)
        return True

    def finish_run(self, collection_id, **kwargs) -> None:
        summary = kwargs.get("error_summary")
        if summary:
            import json

            self.notes = json.loads(summary)["notes"]


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.slept.append(delay)
        self.now += delay
