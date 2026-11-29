from fastapi.testclient import TestClient

from meme_coin_intelligence.api.app import create_app


def test_execution_cost_check_requires_admin_and_returns_manual_estimate(test_settings) -> None:
    settings = test_settings.model_copy(update={"admin_api_key": "test-admin-key"})
    client = TestClient(create_app(settings))
    payload = {
        "reference_price_usd": "2",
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
    assert body["quote_source"] == "manual_operator_input"
    assert "does not produce a BUY" in body["note"]
