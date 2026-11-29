"""Match PumpSwap pool state to holder account observations."""

import base64
import binascii
import hashlib

from meme_coin_intelligence.collectors.addresses import is_valid_solana_address

PUMP_SWAP_PROGRAM = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
_POOL_TAG = hashlib.sha256(b"account:Pool").digest()[:8]
_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _pubkey_bytes(value: object) -> bytes | None:
    if not isinstance(value, str) or not is_valid_solana_address(value):
        return None
    number = 0
    for character in value:
        number = number * 58 + _ALPHABET.index(character)
    return number.to_bytes(32, "big")


def match_pumpswap_vault(
    payload: object, *, pool: str, mint: str, accounts: list[dict]
) -> dict | None:
    """Validate the program, Pool discriminator, mint, vault, and token authority."""
    try:
        result = payload["result"]
        account = result["value"]
        slot = result["context"]["slot"]
        encoded, encoding = account["data"]
        if account["owner"] != PUMP_SWAP_PROGRAM or encoding != "base64":
            return None
        data = base64.b64decode(encoded, validate=True)
    except (KeyError, TypeError, ValueError, binascii.Error):
        return None
    # PumpSwap IDL: discriminator, bump, index, creator, base/quote/LP mint, vaults.
    if len(data) < 203 or data[:8] != _POOL_TAG or data[43:75] != _pubkey_bytes(mint):
        return None
    if type(slot) is not int or slot < 0:
        return None
    for row in accounts:
        if (
            isinstance(row, dict)
            and row.get("mint") == mint
            and row.get("owner") == pool
            and _pubkey_bytes(row.get("address")) == data[139:171]
        ):
            return {"pool": pool, "mint": mint, "vault": row["address"], "slot": slot}
    return None
