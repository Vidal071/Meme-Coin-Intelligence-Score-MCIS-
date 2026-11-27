from meme_coin_intelligence.analytics.authorities import normalize_mint_authorities
from meme_coin_intelligence.collectors.source import FetchResult


def _result(parsed):
    return FetchResult(
        endpoint="/",
        request_params={"method": "getAccountInfo"},
        http_status=200,
        raw_body=b"{}",
        parsed=parsed,
        parse_error=None,
        transport_error=None,
    )


def test_normalize_finalized_legacy_mint_revoked_authorities() -> None:
    normalized = normalize_mint_authorities(
        _result(
            {
                "result": {
                    "context": {"slot": 123},
                    "value": {
                        "owner": "token-program-id",
                        "data": {
                            "program": "spl-token",
                            "parsed": {
                                "type": "mint",
                                "info": {"mintAuthority": None, "freezeAuthority": None},
                            },
                        },
                    },
                }
            }
        )
    )
    assert normalized == {
        "complete": True,
        "token_program": "spl-token",
        "program_owner": "token-program-id",
        "slot": 123,
        "mint_authority_address": None,
        "freeze_authority_address": None,
        "mint_authority_revoked": True,
        "freeze_authority_revoked": True,
        "reason": None,
    }


def test_normalize_token_2022_active_authorities() -> None:
    normalized = normalize_mint_authorities(
        _result(
            {
                "result": {
                    "context": {"slot": 124},
                    "value": {
                        "owner": "token-2022-program-id",
                        "data": {
                            "program": "spl-token-2022",
                            "parsed": {
                                "type": "mint",
                                "info": {
                                    "mintAuthority": "mint-auth",
                                    "freezeAuthority": "freeze-auth",
                                },
                            },
                        },
                    },
                }
            }
        )
    )
    assert normalized["complete"] is True
    assert normalized["mint_authority_revoked"] is False
    assert normalized["freeze_authority_revoked"] is False


def test_unknown_or_unparsed_account_never_means_authority_revoked() -> None:
    normalized = normalize_mint_authorities(
        _result(
            {
                "result": {
                    "context": {"slot": 125},
                    "value": {"owner": "unknown", "data": ["encoded", "base64"]},
                }
            }
        )
    )
    assert normalized["complete"] is False
    assert normalized["mint_authority_revoked"] is None
    assert normalized["freeze_authority_revoked"] is None
    assert normalized["reason"] == "mint_parser_unsupported"
