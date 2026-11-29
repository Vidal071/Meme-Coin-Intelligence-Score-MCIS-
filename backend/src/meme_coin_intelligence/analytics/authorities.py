"""Conservative normalization for parsed Solana mint account authority state."""

from typing import Any

from meme_coin_intelligence.collectors.source import FetchResult

_SUPPORTED_PROGRAMS = {"spl-token", "spl-token-2022"}
_KNOWN_TOKEN_2022_EXTENSIONS = {
    "transferFeeConfig",
    "mintCloseAuthority",
    "confidentialTransferMint",
    "defaultAccountState",
    "nonTransferable",
    "interestBearingConfig",
    "permanentDelegate",
    "transferHook",
    "confidentialTransferFeeConfig",
    "metadataPointer",
    "tokenMetadata",
    "groupPointer",
    "tokenGroup",
    "groupMemberPointer",
    "tokenGroupMember",
    "confidentialMintBurn",
    "scaledUiAmountConfig",
    "pausableConfig",
    "permissionedBurnConfig",
}
_INFORMATIONAL_EXTENSIONS = {
    "metadataPointer",
    "tokenMetadata",
    "groupPointer",
    "tokenGroup",
    "groupMemberPointer",
    "tokenGroupMember",
}


def normalize_mint_authorities(fetched: FetchResult) -> dict[str, Any]:
    """Return unknowns unless RPC parsed the queried account as a complete mint."""
    unknown = {
        "complete": False,
        "token_program": None,
        "program_owner": None,
        "slot": None,
        "mint_authority_address": None,
        "freeze_authority_address": None,
        "mint_authority_revoked": None,
        "freeze_authority_revoked": None,
        "reason": "provider_response_invalid",
    }
    if (
        fetched.http_status is None
        or not 200 <= fetched.http_status < 300
        or fetched.transport_error is not None
        or fetched.parse_error is not None
        or not isinstance(fetched.parsed, dict)
    ):
        return unknown
    result = fetched.parsed.get("result")
    if not isinstance(result, dict):
        return unknown
    context = result.get("context")
    slot = context.get("slot") if isinstance(context, dict) else None
    slot = slot if isinstance(slot, int) and not isinstance(slot, bool) and slot >= 0 else None
    account = result.get("value")
    if not isinstance(account, dict):
        return {**unknown, "slot": slot, "reason": "mint_account_missing"}
    data = account.get("data")
    if not isinstance(data, dict) or data.get("program") not in _SUPPORTED_PROGRAMS:
        return {**unknown, "slot": slot, "reason": "mint_parser_unsupported"}
    parsed = data.get("parsed")
    info = parsed.get("info") if isinstance(parsed, dict) else None
    if not isinstance(parsed, dict) or parsed.get("type") != "mint" or not isinstance(info, dict):
        return {**unknown, "slot": slot, "reason": "mint_data_invalid"}
    mint_authority = info.get("mintAuthority")
    freeze_authority = info.get("freezeAuthority")
    if not _address_or_null(mint_authority) or not _address_or_null(freeze_authority):
        return {**unknown, "slot": slot, "reason": "authority_fields_missing_or_invalid"}
    owner = account.get("owner")
    if not isinstance(owner, str) or not owner:
        return {**unknown, "slot": slot, "reason": "program_owner_missing"}
    extensions = _token_2022_extension_evidence(data, info)
    return {
        "complete": True,
        "token_program": data["program"],
        "program_owner": owner,
        "slot": slot,
        "mint_authority_address": mint_authority,
        "freeze_authority_address": freeze_authority,
        "mint_authority_revoked": mint_authority is None,
        "freeze_authority_revoked": freeze_authority is None,
        "token_2022_extensions": extensions,
        "reason": None,
    }


def _token_2022_extension_evidence(data: dict, info: dict) -> dict[str, Any]:
    if data.get("program") == "spl-token":
        return {"complete": True, "extensions": [], "review_required": False, "reason": None}
    # Agave omits this field when its parsed mint extension vector is empty.
    reported = info.get("extensions", [])
    if not isinstance(reported, list):
        return {
            "complete": False,
            "extensions": None,
            "review_required": None,
            "reason": "parsed_extension_list_missing",
        }
    names: set[str] = set()
    for item in reported:
        if not isinstance(item, dict):
            return {
                "complete": False,
                "extensions": None,
                "review_required": None,
                "reason": "parsed_extension_entry_invalid",
            }
        name = item.get("extension")
        if not isinstance(name, str) or name not in _KNOWN_TOKEN_2022_EXTENSIONS:
            return {
                "complete": False,
                "extensions": None,
                "review_required": None,
                "reason": "parsed_extension_unknown_or_invalid",
            }
        names.add(name)
    ordered = sorted(names)
    return {
        "complete": True,
        "extensions": ordered,
        "review_required": any(name not in _INFORMATIONAL_EXTENSIONS for name in ordered),
        "reason": None,
    }


def _address_or_null(value: object) -> bool:
    return value is None or (isinstance(value, str) and bool(value.strip()))
