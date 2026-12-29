"""Solana addresses and signed messages, with no Solana SDK: base58 and ed25519 (the `cryptography` package).

A wallet proves ownership by signing a plain UTF-8 message (Phantom / Solflare / Backpack `signMessage`). A Solana address is
the ed25519 public key itself, base58-encoded (32 bytes). A transaction signature is 64 bytes, base58 (87-88 characters)."""

from __future__ import annotations

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_INDEX = {c: i for i, c in enumerate(ALPHABET)}


def b58decode(s: str) -> bytes:
    """Raises ValueError on a character outside the base58 alphabet."""
    n = 0
    for ch in s:
        if ch not in _INDEX:
            raise ValueError("not base58")
        n = n * 58 + _INDEX[ch]
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\x00" * (len(s) - len(s.lstrip("1"))) + body


def b58encode(b: bytes) -> str:
    n = int.from_bytes(b, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = ALPHABET[r] + out
    return "1" * (len(b) - len(b.lstrip(b"\x00"))) + out


def _decoded(s: str, size: int) -> bytes | None:
    s = (s or "").strip()
    if not 32 <= len(s) <= 90:
        return None
    try:
        raw = b58decode(s)
    except ValueError:
        return None
    return raw if len(raw) == size else None


def is_address(s: str) -> bool:
    """A well-formed Solana public key (32 bytes, base58). It does not say the account exists."""
    return _decoded(s, 32) is not None


def is_tx_signature(s: str) -> bool:
    return _decoded(s, 64) is not None


def verify(address: str, message: str, signature: bytes) -> bool:
    """True when `signature` (64 raw bytes) is `address`'s ed25519 signature of the UTF-8 `message`."""
    key = _decoded(address, 32)
    if key is None or len(signature) != 64:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(signature, message.encode("utf-8"))
    except (InvalidSignature, ValueError):
        return False
    return True
