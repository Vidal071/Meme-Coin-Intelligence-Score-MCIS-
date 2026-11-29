import base64
import hashlib

from meme_coin_intelligence.analytics.pool_vaults import (
    PUMP_SWAP_PROGRAM,
    match_pumpswap_vault,
)


def test_vault_requires_matching_pool_authority_and_program():
    mint = "1" * 32
    vault = "1" * 31 + "2"
    pool = "1" * 31 + "3"
    state = bytearray(203)
    state[:8] = hashlib.sha256(b"account:Pool").digest()[:8]
    state[170] = 1
    account = {
        "owner": PUMP_SWAP_PROGRAM,
        "data": [base64.b64encode(state).decode(), "base64"],
    }
    payload = {"result": {"context": {"slot": 7}, "value": account}}
    row = {"address": vault, "mint": mint, "owner": pool}
    assert match_pumpswap_vault(payload, pool=pool, mint=mint, accounts=[row]) == {
        "vault": vault, "mint": mint, "pool": pool, "slot": 7,
    }
    assert match_pumpswap_vault(
        payload, pool=pool, mint=mint, accounts=[{**row, "owner": vault}]
    ) is None
    account["owner"] = vault
    assert match_pumpswap_vault(payload, pool=pool, mint=mint, accounts=[row]) is None
