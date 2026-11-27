"""Shared fixtures. Database tests refuse any database other than meme_intel_test."""

import os
from pathlib import Path

import pytest
from sqlalchemy.engine.url import make_url

from meme_coin_intelligence.core.config import Settings

_TEST_DATABASE_NAME = "meme_intel_test"


def _load_env_file() -> None:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / ".env"
        anchor = parent / "infra" / "docker-compose.yml"
        if not anchor.is_file():
            continue
        if not candidate.is_file():
            return
        for line in candidate.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())
        return


_load_env_file()


@pytest.fixture
def test_settings() -> Settings:
    url = os.environ.get("TEST_DATABASE_URL", "")
    database_name = make_url(url).database if url else None
    if database_name != _TEST_DATABASE_NAME:
        pytest.fail("TEST_DATABASE_URL must point at meme_intel_test")
    return Settings(database_url=url, env="test")
