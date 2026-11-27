"""Deterministic 32-byte Solana addresses for collector tests."""

_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def address_for(seed: int) -> str:
    raw = seed.to_bytes(32, "big")
    zeros = 0
    for byte in raw:
        if byte != 0:
            break
        zeros += 1
    number = int.from_bytes(raw, "big")
    characters: list[str] = []
    while number:
        number, remainder = divmod(number, 58)
        characters.append(_ALPHABET[remainder])
    return ("1" * zeros) + "".join(reversed(characters))
