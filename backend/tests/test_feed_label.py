"""The feed label is the text a UI should show."""

from httpx import ASGITransport, AsyncClient

from meme_coin_intelligence.api.app import create_app
from meme_coin_intelligence.collectors.labels import DEXSCREENER_OBSERVATION_LABEL
from meme_coin_intelligence.core.config import Settings


async def test_feed_endpoint_names_observed_tokens_only() -> None:
    settings = Settings(
        database_url="postgresql+psycopg://meme:secret@127.0.0.1:5433/meme_intel_test",
        env="test",
    )
    app = create_app(settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/feeds/dex-screener")
    app.state.engine.dispose()
    assert response.status_code == 200
    body = response.json()
    assert body["label"] == DEXSCREENER_OBSERVATION_LABEL
    assert body["label"] == "token teramati dari feed DEX Screener"
    assert "semua token baru" not in response.text
