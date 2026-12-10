"""The sealed box opens with the recipient key, and the core matches RFC 7914."""

import struct

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import x25519
from cryptography.hazmat.primitives.poly1305 import Poly1305

from tbhbdev.support import sealed_box

SALSA20_8_INPUT = (
    "7e879a214f3ec9867ca940e641718f26baee555b8c61c1b50df846116dcd3b1d"
    "ee24f319df9b3d8514121e4b5ac5aa3276021d2909c74829edebc68db8b8c25e"
)
SALSA20_8_OUTPUT = (
    "a41f859c6608cc993b81cacb020cef05044b2181a2fd337dfd7b1c6396682f29"
    "b4393168e3c9e6bcfe6bc5b7a06d96bae424cc102c91745c24ad673dc7618f81"
)


def test_core_matches_the_rfc_vector() -> None:
    words = list(struct.unpack("<16I", bytes.fromhex(SALSA20_8_INPUT)))
    mixed = sealed_box.double_rounds(words, 4)
    added = [(m + w) & sealed_box.MASK for m, w in zip(mixed, words, strict=True)]
    assert struct.pack("<16I", *added).hex() == SALSA20_8_OUTPUT


def test_seal_opens_with_the_recipient_key() -> None:
    private = x25519.X25519PrivateKey.generate()
    public = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    message = b"m" * 100
    box = sealed_box.seal(message, public)
    sender, tag, body = box[:32], box[32:48], box[48:]
    nonce = sealed_box.hashlib.blake2b(sender + public, digest_size=24).digest()
    shared = private.exchange(x25519.X25519PublicKey.from_public_bytes(sender))
    stream = sealed_box.xsalsa20(
        sealed_box.hsalsa20(shared, bytes(16)), nonce, 32 + len(body)
    )
    Poly1305.verify_tag(stream[:32], body, tag)
    assert bytes(a ^ b for a, b in zip(body, stream[32:], strict=False)) == message
