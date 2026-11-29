import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.solana_keys import address_for
from tests.test_pair_batch import _seed, _session
from tests.test_quality import _market

from meme_coin_intelligence.analytics.service import current_rankings
from meme_coin_intelligence.api.app import create_app
from meme_coin_intelligence.db.models import (
    CollectionRun,
    MarketCandle,
    MCISEvaluation,
    Pair,
    RawPayload,
    Token,
    TokenSecuritySnapshot,
)
from meme_coin_intelligence.services.pair_batch import record_pair_batch


def test_admin_evaluation_is_persisted_and_incomplete_data_stays_watch(test_settings) -> None:
    token = address_for(uuid.uuid4().int)
    quote = address_for(uuid.uuid4().int)
    pair = address_for(uuid.uuid4().int)
    # Later evidence captured at now + 1s must already be in the past when ranked.
    now = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=2)
    payload = [_market(pair, token, quote, liquidity=20000, volume=1000, buys=20, sells=10)]
    collection_id, raw_id = _seed(test_settings, payload, now)
    with _session(test_settings) as session:
        record_pair_batch(
            session,
            collection_id=collection_id,
            raw_payload_id=raw_id,
            researched_address=token,
            captured_at=now,
            raw_pairs=payload,
            evaluated_at=now,
            max_age=timedelta(seconds=900),
        )
    settings = test_settings.model_copy(update={"admin_api_key": "test-admin-key"})
    client = TestClient(create_app(settings))
    denied = client.post("/api/v1/mcis/evaluate")
    assert denied.status_code == 401
    response = client.post(
        "/api/v1/mcis/evaluate?limit=500", headers={"X-Admin-Key": "test-admin-key"}
    )
    assert response.status_code == 200
    item = next(
        (row for row in response.json()["items"] if row["token_address"] == token), None
    )
    assert item is not None, response.json()
    assert item["score"] is None
    assert item["signal"] == "WATCH"
    assert item["risk_status"] == "UNKNOWN"
    rejected_entry = client.post(
        "/api/v1/paper-trading/open",
        headers={"X-Admin-Key": "test-admin-key"},
        json={
            "evaluation_id": item["evaluation_id"],
            "entry_snapshot_id": item["snapshot_id"],
            "sol_usd_price": "200",
            "size_sol": "0.05",
            "fee_bps_per_side": "100",
        },
    )
    assert rejected_entry.status_code == 409
    assert rejected_entry.json()["detail"] == "evaluation_not_eligible_for_paper_entry"
    with _session(test_settings) as session:
        token_id = session.scalar(select(Token.id).where(Token.address == token))
        vault_address = address_for(uuid.uuid4().int)
        session.add(
            TokenSecuritySnapshot(
                token_id=token_id,
                collection_id=collection_id,
                raw_payload_id=raw_id,
                provider="pumpswap_vault",
                captured_at=now,
                normalization_version=1,
                normalized_evidence={
                    "pool_vault": {"pool": pair, "mint": token, "vault": vault_address, "slot": 123}
                },
            )
        )
        session.add(
            TokenSecuritySnapshot(
                id=uuid.uuid4(),
                token_id=token_id,
                collection_id=collection_id,
                raw_payload_id=raw_id,
                provider="helius",
                captured_at=now,
                normalization_version=1,
                normalized_evidence={
                    "holder_scan": {"complete": True, "top10_holder_pct": "42"}
                },
            )
        )
        session.add(
            TokenSecuritySnapshot(
                id=uuid.uuid4(),
                token_id=token_id,
                collection_id=collection_id,
                raw_payload_id=raw_id,
                provider="rugcheck",
                captured_at=now,
                normalization_version=1,
                normalized_evidence={
                    "rugcheck_summary": {
                        "provider_score_raw": 12,
                        "provider_score_normalised": 7,
                        "lp_locked_pct": None,
                        "risks": [],
                    }
                },
            )
        )
        session.add(
            TokenSecuritySnapshot(
                id=uuid.uuid4(),
                token_id=token_id,
                collection_id=collection_id,
                raw_payload_id=raw_id,
                provider="solana_rpc",
                captured_at=now,
                normalization_version=1,
                normalized_evidence={
                    "mint_authorities": {
                        "complete": True,
                        "mint_authority_revoked": True,
                        "freeze_authority_revoked": False,
                        "slot": 123,
                    }
                },
            )
        )
        pair_id = session.scalar(select(Pair.id).where(Pair.pair_address == pair))
        latest_bucket_end = datetime.fromtimestamp(
            int(now.timestamp()) // 300 * 300, tz=UTC
        )
        first_bar = latest_bucket_end - timedelta(minutes=10)
        for bar_start, low, high, close, candle_volume in (
            (first_bar, 8, 10, 9, 10),
            (first_bar + timedelta(minutes=5), 9, 12, 11, 15),
        ):
            for minute in range(5):
                session.add(
                    MarketCandle(
                        id=uuid.uuid4(),
                        token_id=token_id,
                        pair_id=pair_id,
                        collection_id=collection_id,
                        raw_payload_id=raw_id,
                        provider="geckoterminal",
                        interval="1m",
                        opened_at=bar_start + timedelta(minutes=minute),
                        observed_at=now,
                        open=Decimal(low),
                        high=Decimal(high),
                        low=Decimal(low),
                        close=Decimal(close),
                        volume=Decimal(candle_volume),
                        quality_flags=None,
                        normalization_version=1,
                    )
                )
        session.commit()
    ranking = client.get("/api/v1/mcis/rankings?limit=500")
    assert ranking.status_code == 200
    ranked_item = next(row for row in ranking.json()["items"] if row["token_address"] == token)
    assert ranked_item["components"]["holders"] is None
    assert ranked_item["liquidity_pair_evidence"]["pool"] == pair
    assert ranked_item["liquidity_pair_evidence"]["vault"] == vault_address
    assert ranked_item["liquidity_pair_evidence"]["verified_check"] == "vault_identity"
    assert ranked_item["holder_evidence"]["complete"] is True
    assert ranked_item["holder_evidence"]["top10_holder_pct"] == "42"
    assert ranked_item["holder_evidence"]["scoring_eligible"] is False
    assert ranked_item["holder_evidence"]["scoring_blocker"] == (
        "holder_account_classification_unverified"
    )
    assert ranked_item["security_input_blockers"] == {
        "top10_holder_pct": "holder_account_classification_unverified",
        "holder_risk_clear": "holder_account_classification_unverified",
        "liquidity_risk_clear": "liquidity_pair_risk_check_missing",
        "honeypot_detected": "risk_check_coverage_unknown",
        "rug_indicator_detected": "risk_check_coverage_unknown",
    }
    assert ranked_item["rugcheck_evidence"]["provider_score_raw"] == 12
    assert ranked_item["rugcheck_evidence"]["provider_score_normalised"] == 7
    assert ranked_item["authority_evidence"]["mint_authority_revoked"] is True
    assert ranked_item["authority_evidence"]["freeze_authority_revoked"] is False
    assert ranked_item["price_action_evidence"] == {
        "points": 10,
        "entry_confirmed": True,
        "reason": "volume_confirmed_breakout",
    }
    assert ranked_item["components"]["price_action"] == 10
    assert ranked_item["score"] is None
    assert ranked_item["signal"] == "REJECT"
    assert ranked_item["risk_status"] == "REJECT"
    incomplete_run_id = uuid.uuid4()
    incomplete_raw_id = uuid.uuid4()
    with _session(test_settings) as session:
        session.add(
            CollectionRun(
                collection_id=incomplete_run_id,
                source="dexscreener",
                started_at=now + timedelta(seconds=1),
                finished_at=now + timedelta(seconds=2),
                status="success",
                candidates=1,
                succeeded=1,
                skipped=0,
                failed=0,
                error_summary=None,
            )
        )
        session.add(
            RawPayload(
                id=incomplete_raw_id,
                collection_id=incomplete_run_id,
                source="helius",
                endpoint="/getTokenAccounts",
                request_params={"mint": token},
                fetched_at=now,
                http_status=200,
                payload={},
                payload_hash=uuid.uuid4().hex,
            )
        )
        rugcheck_raw_id = uuid.uuid4()
        session.add(
            RawPayload(
                id=rugcheck_raw_id,
                collection_id=incomplete_run_id,
                source="rugcheck",
                endpoint="/v1/tokens/summary",
                request_params={"mint": token},
                fetched_at=now + timedelta(seconds=1),
                http_status=200,
                payload=[],
                payload_hash=uuid.uuid4().hex,
            )
        )
        session.add(
            TokenSecuritySnapshot(
                id=uuid.uuid4(),
                token_id=token_id,
                collection_id=incomplete_run_id,
                raw_payload_id=incomplete_raw_id,
                provider="helius",
                captured_at=now,
                normalization_version=1,
                normalized_evidence={
                    "holder_scan": {
                        "complete": False,
                        "top10_holder_pct": None,
                        "reason": "scan_incomplete",
                    }
                },
            )
        )
        authority_raw_id = uuid.uuid4()
        session.add(
            RawPayload(
                id=authority_raw_id,
                collection_id=incomplete_run_id,
                source="helius",
                endpoint="/",
                request_params={"method": "getAccountInfo", "mint": token},
                fetched_at=now + timedelta(seconds=1),
                http_status=200,
                payload={},
                payload_hash=uuid.uuid4().hex,
            )
        )
        session.add(
            TokenSecuritySnapshot(
                id=uuid.uuid4(),
                token_id=token_id,
                collection_id=incomplete_run_id,
                raw_payload_id=rugcheck_raw_id,
                provider="rugcheck",
                captured_at=now + timedelta(seconds=1),
                normalization_version=1,
                normalized_evidence=None,
            )
        )
        session.add(
            TokenSecuritySnapshot(
                id=uuid.uuid4(),
                token_id=token_id,
                collection_id=incomplete_run_id,
                raw_payload_id=authority_raw_id,
                provider="solana_rpc",
                captured_at=now + timedelta(seconds=1),
                normalization_version=1,
                normalized_evidence={
                    "mint_authorities": {"complete": False, "reason": "unsupported"}
                },
            )
        )
        session.commit()
    ranking = client.get("/api/v1/mcis/rankings?limit=500")
    ranked_item = next(row for row in ranking.json()["items"] if row["token_address"] == token)
    assert ranked_item["holder_evidence"]["complete"] is False
    assert ranked_item["holder_evidence"]["top10_holder_pct"] is None
    assert ranked_item["holder_evidence"]["scoring_blocker"] == "holder_scan_incomplete"
    assert ranked_item["security_input_blockers"]["top10_holder_pct"] == "holder_scan_incomplete"
    assert ranked_item["security_input_blockers"]["honeypot_detected"] == (
        "fresh_risk_report_missing"
    )
    assert ranked_item["rugcheck_evidence"] is None
    assert ranked_item["authority_evidence"]["complete"] is False
    assert ranked_item["authority_evidence"].get("mint_authority_revoked") is None
    assert ranked_item["components"]["holders"] is None
    with _session(test_settings) as session:
        later = current_rankings(session, now=now + timedelta(seconds=902), limit=500)
    expired = next(row for row in later if row["token_address"] == token)
    assert expired["liquidity_pair_evidence"] is None
    assert expired["holder_evidence"] is None
    assert expired["rugcheck_evidence"] is None
    assert expired["authority_evidence"] is None
    assert expired["security_input_blockers"]["top10_holder_pct"] == "fresh_holder_scan_missing"
    assert expired["security_input_blockers"]["rug_indicator_detected"] == (
        "fresh_risk_report_missing"
    )
    assert expired["signal"] == "WATCH"
    assert expired["score"] is None
    backtest = client.post(
        "/api/v1/mcis/backtest",
        headers={"X-Admin-Key": "test-admin-key"},
        json={
            "sol_usd_price": "200",
            "horizon_minutes": 15,
            "fee_bps_per_side": "100",
            "slippage_bps_per_side": "100",
        },
    )
    assert backtest.status_code == 200
    assert backtest.json()["trade_count"] == 0
    with _session(test_settings) as session:
        stored = session.scalar(
            select(MCISEvaluation).where(
                MCISEvaluation.snapshot_id == uuid.UUID(item["snapshot_id"])
            )
        )
        assert stored is not None
        assert stored.decision == "WATCH"
        assert stored.score is None
