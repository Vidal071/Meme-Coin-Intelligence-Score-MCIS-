"""Structured JSON logging. Connection strings are redacted before they are written."""

import json
import logging
import re
import sys
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from typing import Any

_collection_id: ContextVar[str | None] = ContextVar("collection_id", default=None)
_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)

_USERINFO_PASSWORD = re.compile(r"(://[^:/?#\s]+:)([^@/\s]+)@")
_LOGGER_NAME = "meme_coin_intelligence"


def set_collection_id(value: str | None) -> Token[str | None]:
    return _collection_id.set(_clean_id(value))


def reset_collection_id(token: Token[str | None]) -> None:
    _collection_id.reset(token)


def set_correlation_id(value: str | None) -> Token[str | None]:
    return _correlation_id.set(_clean_id(value))


def reset_correlation_id(token: Token[str | None]) -> None:
    _correlation_id.reset(token)


def redact(message: str) -> str:
    return _USERINFO_PASSWORD.sub(r"\1***@", message)


class _ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.collection_id = _collection_id.get()
        record.correlation_id = _correlation_id.get()
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
            "collection_id": getattr(record, "collection_id", None),
            "correlation_id": getattr(record, "correlation_id", None),
        }
        error_type = getattr(record, "error_type", None)
        if error_type:
            payload["error_type"] = error_type
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(level: str) -> None:
    logger = logging.getLogger(_LOGGER_NAME)
    logger.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(_ContextFilter())
    handler.setFormatter(_JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(level.upper())
    logger.propagate = False


def get_logger(name: str | None = None) -> logging.Logger:
    if name is None:
        return logging.getLogger(_LOGGER_NAME)
    return logging.getLogger(f"{_LOGGER_NAME}.{name}")


def _clean_id(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.replace("\r", "").replace("\n", "").strip()
    if not cleaned:
        return None
    return cleaned[:128]
