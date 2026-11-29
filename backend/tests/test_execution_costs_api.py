import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.solana_keys import address_for
from tests.test_pair_batch import _seed, _session
from tests.test_quality import _market

from meme_coin_intelligence.analytics.service import current_rankings
from meme_coin_intelligence.api.app import create_app
from meme_coin_intelligence.db.models import ExecutionCostCheck, TokenSnapshot
from meme_coin_intelligence.services.pair_batch import record_pair_batch


def test_execution_cost_check_requires_admin_and_returns_manual_estimate(test_settings) -> None:
    token = address_for(uuid.uuid4().int)
    quote = address_for(uuid.uuid4().int)
    pair = address_for(uuid.uuid4().int)
    now = datetime.now(UTC).replace(microsecond=0)
    market = [_market(pair, token, quote, price="2", liquidity=20000)]
    collection_id, raw_id = _seed(test_settings, market, now)
    with _session(test_settings) as session:
        record_pair_batch(
            session,
            collection_id=collection_id,
            raw_payload_id=raw_id,
            researched_address=token,
            captured_at=now,
            raw_pairs=market,
            evaluated_at=now,
            max_age=timedelta(seconds=900),
        )
        snapshot_id = session.scalar(
            select(TokenSnapshot.id).where(TokenSnapshot.collection_id == collection_id)
        )
    settings = test_settings.model_copy(update={"admin_api_key": "test-admin-key"})
    client = TestClient(create_app(settings))
    payload = {
        "snapshot_id": str(snapshot_id),
        "quote_observed_at": now.isoformat(),
        "sol_usd_price": "100",
        "buy_size_sol": "0.05",
        "buy_quote_tokens": "2.5",
        "sell_quote_sol": "0.0495",
        "fee_bps_per_side": "100",
        "network_cost_sol_per_side": "0",
        "maximum_allowed_bps": "300",
    }
    denied = client.post("/api/v1/mcis/execution-cost-check", json=payload)
    assert denied.status_code == 401
    response = client.post(
        "/api/v1/mcis/execution-cost-check",
        headers={"X-Admin-Key": "test-admin-key"},
        json=payload,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["estimated_round_trip_cost_bps"] == "300.00"
    assert body["passed"] is True
    assert body["quote_source"] == "axiom_manual"
    with _session(test_settings) as session:
        evidence = session.get(ExecutionCostCheck, uuid.UUID(body["check_id"]))
        assert evidence is not None
        assert evidence.snapshot_id == snapshot_id
        assert evidence.estimated_round_trip_cost_bps == 300
    assert "does not produce a BUY" in body["note"]
    ranking = client.get("/api/v1/mcis/rankings?limit=500")
    assert ranking.status_code == 200
    item = next(row for row in ranking.json()["items"] if row["snapshot_id"] == str(snapshot_id))
    assert item["execution_cost_evidence"]["passed"] is True
    assert item["execution_cost_evidence"]["estimated_round_trip_cost_bps"] == "300.00"
    assert item["signal"] == "WATCH"
    with _session(test_settings) as session:
        later = current_rankings(session, now=now + timedelta(seconds=61), limit=500)
    expired_item = next(row for row in later if row["snapshot_id"] == str(snapshot_id))
    assert expired_item["execution_cost_evidence"] is None
    assert expired_item["signal"] == "WATCH"
