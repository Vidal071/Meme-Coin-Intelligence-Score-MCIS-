"""Classify token-profile entries before any pair request."""

from dataclasses import dataclass
from typing import Any

from meme_coin_intelligence.collectors.addresses import is_valid_solana_address


@dataclass(frozen=True)
class ProfileDecision:
    chain_id: str | None
    token_address: str | None
    keep: bool
    reason: str | None


def classify_profiles(parsed: Any) -> list[ProfileDecision]:
    decisions: list[ProfileDecision] = []
    seen: set[str] = set()
    for entry in _entries(parsed):
        if not isinstance(entry, dict):
            decisions.append(ProfileDecision(None, None, False, "malformed_profile"))
            continue
        chain = entry.get("chainId")
        address = entry.get("tokenAddress")
        chain_text = chain if isinstance(chain, str) else None
        address_text = address if isinstance(address, str) else None
        if chain_text is None or chain_text.strip() == "":
            decisions.append(ProfileDecision(chain_text, address_text, False, "missing_chain_id"))
            continue
        if chain_text.strip().casefold() != "solana":
            decisions.append(ProfileDecision(chain_text, address_text, False, "non_solana_chain"))
            continue
        if not is_valid_solana_address(address_text):
            decisions.append(
                ProfileDecision(chain_text, address_text, False, "invalid_solana_address")
            )
            continue
        if address_text in seen:
            decisions.append(ProfileDecision(chain_text, address_text, False, "duplicate_address"))
            continue
        seen.add(address_text)
        decisions.append(ProfileDecision(chain_text, address_text, True, None))
    return decisions


def _entries(parsed: Any) -> list[Any]:
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict):
        data = parsed.get("data")
        if isinstance(data, list):
            return data
        if "chainId" in parsed or "tokenAddress" in parsed:
            return [parsed]
    return []
