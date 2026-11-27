"""Health check against the separate test database."""

from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.engine.url import make_url

from meme_coin_intelligence.api.app import create_app
from meme_coin_intelligence.core.config import Settings
from meme_coin_intelligence.db.session import check_database, create_db_engine


async def test_health_ok_on_test_database(test_settings: Settings) -> None:
    app = create_app(test_settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")
    app.state.engine.dispose()

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    assert "password" not in response.text
    assert response.headers["x-correlation-id"]


async def test_health_reports_unavailable_when_database_rejects_connection() -> None:
    settings = Settings(
        database_url="postgresql+psycopg://meme:wrong-password@127.0.0.1:5433/meme_intel_test",
        env="test",
    )
    app = create_app(settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")
    app.state.engine.dispose()

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "unavailable"}
    assert "wrong-password" not in response.text


def test_connects_to_the_separate_test_database(test_settings: Settings) -> None:
    assert make_url(test_settings.database_url).database == "meme_intel_test"
    engine = create_db_engine(test_settings.database_url)
    try:
        with engine.connect() as connection:
            current = connection.execute(text("SELECT current_database()")).scalar_one()
            check_database(engine)
    finally:
        engine.dispose()
    assert current == "meme_intel_test"
