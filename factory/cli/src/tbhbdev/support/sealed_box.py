"""libsodium's ``crypto_box_seal``, which GitHub requires for Actions secrets.

The ``cryptography`` package has X25519 and Poly1305 but no XSalsa20, so the
Salsa20 core lives here.
"""

import hashlib
import struct

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import x25519
from cryptography.hazmat.primitives.poly1305 import Poly1305

MASK = 0xFFFFFFFF
SIGMA = struct.unpack("<4I", b"expand 32-byte k")
BLOCK = 64
KEY = 32
TAG = 16
ROUND_PAIRS = 10
COLUMNS = ((0, 4, 8, 12), (5, 9, 13, 1), (10, 14, 2, 6), (15, 3, 7, 11))
ROWS = ((0, 1, 2, 3), (5, 6, 7, 4), (10, 11, 8, 9), (15, 12, 13, 14))


def rotl(value: int, bits: int) -> int:
    return ((value << bits) | (value >> (32 - bits))) & MASK


def double_rounds(state: list[int], pairs: int) -> list[int]:
    x = list(state)
    for _ in range(pairs):
        for group in (COLUMNS, ROWS):
            for a, b, c, d in group:
                x[b] ^= rotl((x[a] + x[d]) & MASK, 7)
                x[c] ^= rotl((x[b] + x[a]) & MASK, 9)
                x[d] ^= rotl((x[c] + x[b]) & MASK, 13)
                x[a] ^= rotl((x[d] + x[c]) & MASK, 18)
    return x


def layout(key: bytes, tail: list[int]) -> list[int]:
    k = struct.unpack("<8I", key)
    return [SIGMA[0], *k[:4], SIGMA[1], *tail[:4], SIGMA[2], *k[4:], SIGMA[3]]


def hsalsa20(key: bytes, nonce: bytes) -> bytes:
    x = double_rounds(layout(key, list(struct.unpack("<4I", nonce))), ROUND_PAIRS)
    return struct.pack("<8I", *(x[i] for i in (0, 5, 10, 15, 6, 7, 8, 9)))


def xsalsa20(key: bytes, nonce: bytes, length: int) -> bytes:
    """The first LENGTH keystream bytes for a 32-byte KEY and 24-byte NONCE."""
    subkey = hsalsa20(key, nonce[:16])
    tail = list(struct.unpack("<2I", nonce[16:]))
    out = bytearray()
    for counter in range(-(-length // BLOCK)):
        state = layout(subkey, [*tail, counter, 0])
        mixed = double_rounds(state, ROUND_PAIRS)
        words = (m + s for m, s in zip(mixed, state, strict=True))
        out += struct.pack("<16I", *(word & MASK for word in words))
    return bytes(out[:length])


def seal(message: bytes, recipient: bytes) -> bytes:
    """Encrypt MESSAGE to the 32-byte X25519 key RECIPIENT, as libsodium does."""
    ephemeral = x25519.X25519PrivateKey.generate()
    public = ephemeral.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    nonce = hashlib.blake2b(public + recipient, digest_size=24).digest()
    shared = ephemeral.exchange(x25519.X25519PublicKey.from_public_bytes(recipient))
    stream = xsalsa20(hsalsa20(shared, bytes(16)), nonce, KEY + len(message))
    body = bytes(a ^ b for a, b in zip(message, stream[KEY:], strict=False))
    return public + Poly1305.generate_tag(stream[:KEY], body) + body
