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
