"""Solana address checks. The chain id is compared separately."""

_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_INDEX = {character: index for index, character in enumerate(_ALPHABET)}
_SOLANA_ADDRESS_BYTES = 32


def is_valid_solana_address(value: object) -> bool:
    """Accept a canonical base58 32-byte address and reject surrounding whitespace."""
    if not isinstance(value, str) or value == "" or value != value.strip():
        return False
    if any(character not in _INDEX for character in value):
        return False
    zeros = 0
    for character in value:
        if character != "1":
            break
        zeros += 1
    number = 0
    for character in value:
        number = number * 58 + _INDEX[character]
    if number == 0:
        decoded = b""
    else:
        width = (number.bit_length() + 7) // 8
        decoded = number.to_bytes(width, "big")
    return len(b"\x00" * zeros + decoded) == _SOLANA_ADDRESS_BYTES
