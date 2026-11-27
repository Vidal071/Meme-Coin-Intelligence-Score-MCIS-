"""JSON logs carry correlation fields and omit URL passwords."""

import json

from meme_coin_intelligence.core.logging import (
    configure_logging,
    get_logger,
    reset_collection_id,
    reset_correlation_id,
    set_collection_id,
    set_correlation_id,
)


def test_log_line_includes_ids_and_redacts_password(capsys) -> None:
    configure_logging("INFO")
    correlation = set_correlation_id("corr-1")
    collection = set_collection_id("col-1")
    try:
        get_logger("test").info(
            "connect postgresql+psycopg://meme:supersecret@127.0.0.1:5433/meme_intel"
        )
    finally:
        reset_collection_id(collection)
        reset_correlation_id(correlation)

    line = capsys.readouterr().out.strip().splitlines()[-1]
    payload = json.loads(line)
    assert payload["correlation_id"] == "corr-1"
    assert payload["collection_id"] == "col-1"
    assert payload["message"].endswith("://meme:***@127.0.0.1:5433/meme_intel")
    assert "supersecret" not in line
