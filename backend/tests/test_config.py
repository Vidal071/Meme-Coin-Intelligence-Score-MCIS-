"""Settings reject a blank URL and hide the password from logs of the object."""

import pytest
from pydantic import ValidationError

from meme_coin_intelligence.core.config import Settings


def test_database_url_is_required() -> None:
    with pytest.raises(ValidationError):
        Settings(database_url="   ")


def test_settings_text_hides_password() -> None:
    settings = Settings(
        database_url="postgresql+psycopg://meme:supersecret@127.0.0.1:5433/meme_intel_test",
        env="test",
    )
    rendered = f"{settings!r} {settings}"
    assert "supersecret" not in rendered
    assert settings.collector_batch_size >= 1
    assert settings.collector_rate_limit_per_minute >= 1
    assert settings.collector_max_retry >= 0


def test_direct_url_is_used_for_migrations_only() -> None:
    pooled = "postgresql+psycopg://meme:pooled-secret@pooled.db.prisma.io:5432/postgres?sslmode=require"
    direct = "postgresql+psycopg://meme:direct-secret@db.prisma.io:5432/postgres?sslmode=require"
    settings = Settings(database_url=pooled, direct_database_url=direct)
    assert settings.database_url == pooled
    assert settings.migration_database_url == direct
    assert "direct-secret" not in repr(settings)
    assert "pooled-secret" not in repr(settings)


def test_migrations_fall_back_to_database_url_without_direct_url() -> None:
    pooled = "postgresql+psycopg://meme:secret@localhost:5433/meme_intel_test"
    settings = Settings(database_url=pooled)
    assert settings.migration_database_url == pooled


def test_direct_url_rejects_non_psycopg_driver() -> None:
    with pytest.raises(ValidationError):
        Settings(
            database_url="postgresql+psycopg://meme:secret@localhost:5433/meme_intel_test",
            direct_database_url="postgres://meme:secret@db.prisma.io:5432/postgres",
        )
