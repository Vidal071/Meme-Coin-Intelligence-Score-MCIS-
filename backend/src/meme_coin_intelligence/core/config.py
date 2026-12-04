"""Environment-backed settings. Secrets stay in the environment."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from meme_coin_intelligence.quality.market_context import (
    COMMON_QUOTE_ADDRESSES,
    DOCUMENTED_PAIR_TYPES,
)

_POSTGRES_DRIVER = "postgresql+psycopg://"
# Bump when sampling or evidence normalization meaning changes for stored runs.
COLLECTOR_CONFIG_VERSION = "6"


def _discover_env_file() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "infra" / "docker-compose.yml").is_file():
            candidate = parent / ".env"
            return candidate if candidate.is_file() else None
    return None


class Settings(BaseSettings):
    """Runtime configuration.

    DEX Screener values below were read from
    https://docs.dexscreener.com/api/reference on 2026-11-02:
    `/token-profiles/latest/v1` is 60 requests per minute, and
    `/tokens/v1/{chainId}/{tokenAddresses}` accepts up to 30 comma-separated
    addresses at 300 requests per minute.
    """

    model_config = SettingsConfigDict(
        env_file=_discover_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(min_length=1)
    direct_database_url: str | None = None
    env: Literal["local", "test", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    collector_interval_seconds: float = Field(default=300, gt=0)
    collector_config_version: str = COLLECTOR_CONFIG_VERSION
    collector_batch_size: int = Field(default=30, ge=1)
    collector_rate_limit_per_minute: int = Field(default=60, ge=1)
    collector_timeout_seconds: float = Field(default=20, gt=0)
    collector_max_retry: int = Field(default=3, ge=0)
    collector_retry_initial_seconds: float = Field(default=0.5, gt=0)
    collector_retry_jitter_seconds: float = Field(default=0.5, ge=0)
    collector_retry_max_backoff_seconds: float = Field(default=30, gt=0)
    dexscreener_base_url: str = "https://api.dexscreener.com"
    dexscreener_token_profiles_path: str = "/token-profiles/latest/v1"
    dexscreener_tokens_path: str = "/tokens/v1/{chain_id}/{token_addresses}"
    dexscreener_profile_rate_limit_per_minute: int = Field(default=60, ge=1)
    dexscreener_tokens_rate_limit_per_minute: int = Field(default=300, ge=1)
    dexscreener_token_batch_size: int = Field(default=30, ge=1, le=30)
    rugcheck_base_url: str = "https://api.rugcheck.xyz"
    rugcheck_report_path: str = "/v1/tokens/{mint}/report"
    rugcheck_summary_path: str = "/v1/tokens/{mint}/report/summary"
    # RugCheck documents HTTP 429 but no numeric public quota; this is our own guardrail.
    rugcheck_rate_limit_per_minute: int = Field(default=30, ge=1)
    rugcheck_api_key: str = ""
    rugcheck_scan_enabled: bool = False
    rugcheck_max_tokens_per_run: int = Field(default=10, ge=0, le=30)
    helius_base_url: str = "https://mainnet.helius-rpc.com"
    helius_api_key: str = ""
    # Helius Free DAS allowance is 2 requests/second; this project starts at 1 req/s.
    helius_das_rate_limit_per_second: int = Field(default=1, ge=1, le=2)
    helius_token_accounts_page_size: int = Field(default=1000, ge=1, le=1000)
    helius_max_token_accounts_pages: int = Field(default=20, ge=1, le=1000)
    helius_scan_enabled: bool = False
    helius_max_tokens_per_run: int = Field(default=2, ge=0, le=10)
    geckoterminal_base_url: str = "https://api.geckoterminal.com/api/v2"
    # Public API is about 10 calls/minute; this is a conservative local guardrail.
    geckoterminal_rate_limit_per_minute: int = Field(default=5, ge=1, le=10)
    geckoterminal_scan_enabled: bool = False
    geckoterminal_max_tokens_per_run: int = Field(default=5, ge=0, le=10)
    geckoterminal_candle_limit: int = Field(default=15, ge=2, le=1000)
    discovery_reference_enabled: bool = False
    discovery_reference_pages: int = Field(default=1, ge=1, le=10)
    # Our freshness window for a stored snapshot. This is not a DEX Screener limit.
    snapshot_max_age_seconds: int = Field(default=900, gt=0)
    pair_type_by_dex_id: dict[str, str] = Field(
        default_factory=lambda: dict(DOCUMENTED_PAIR_TYPES)
    )
    common_quote_addresses: list[str] = Field(
        default_factory=lambda: list(COMMON_QUOTE_ADDRESSES)
    )
    operations_run_limit: int = Field(default=20, ge=1, le=100)
    admin_api_key: str = ""

    @field_validator("pair_type_by_dex_id")
    @classmethod
    def pair_types_are_documented_labels(cls, value: dict[str, str]) -> dict[str, str]:
        allowed = {"bonding_curve", "amm"}
        cleaned: dict[str, str] = {}
        for key, item in value.items():
            if not isinstance(key, str) or key.strip() == "" or item not in allowed:
                raise ValueError("pair_type_by_dex_id values must be bonding_curve or amm")
            cleaned[key.casefold()] = item
        return cleaned

    @field_validator("database_url", "direct_database_url")
    @classmethod
    def database_url_uses_psycopg(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned.startswith(_POSTGRES_DRIVER):
            raise ValueError("database URLs must use the postgresql+psycopg driver")
        return cleaned

    @property
    def migration_database_url(self) -> str:
        return self.direct_database_url or self.database_url

    def __repr__(self) -> str:
        return (
            "Settings(env="
            f"{self.env!r}, log_level={self.log_level!r}, "
            "database_url='***', admin_api_key='***')"
        )

    def __str__(self) -> str:
        return repr(self)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
