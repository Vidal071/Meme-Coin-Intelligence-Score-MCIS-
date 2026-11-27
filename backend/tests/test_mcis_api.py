import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.solana_keys import address_for
from tests.test_pair_batch import _seed, _session
from tests.test_quality import _market

from meme_coin_intelligence.api.app import create_app
from meme_coin_intelligence.db.models import MCISEvaluation
from meme_coin_intelligence.services.pair_batch import record_pair_batch


def test_admin_evaluation_is_persisted_and_incomplete_data_stays_watch(test_settings) -> None:
    token = address_for(uuid.uuid4().int)
    quote = address_for(uuid.uuid4().int)
    pair = address_for(uuid.uuid4().int)
    now = datetime.now(UTC).replace(microsecond=0)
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
    response = client.post("/api/v1/mcis/evaluate", headers={"X-Admin-Key": "test-admin-key"})
    assert response.status_code == 200
    item = next(row for row in response.json()["items"] if row["token_address"] == token)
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
    ranking = client.get("/api/v1/mcis/rankings?limit=500")
    assert ranking.status_code == 200
    assert any(row["token_address"] == token for row in ranking.json()["items"])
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
