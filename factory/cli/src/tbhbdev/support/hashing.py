# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""SHA-256 hex digests of bytes and text.

Streaming digests and ``hmac`` keep using ``hashlib`` directly.
"""

import hashlib


def sha256_hex(data: bytes) -> str:
    """The SHA-256 of DATA as 64 lowercase hex characters."""
    return hashlib.sha256(data).hexdigest()


def sha256_text_hex(text: str) -> str:
    """The SHA-256 of TEXT encoded as UTF-8, as 64 lowercase hex characters."""
    return sha256_hex(text.encode())
