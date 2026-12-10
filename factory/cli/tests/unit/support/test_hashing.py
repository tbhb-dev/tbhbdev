# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for the SHA-256 hex helpers."""

from tbhbdev.support import hashing

X_DIGEST = "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881"


def test_sha256_hex_of_bytes() -> None:
    assert hashing.sha256_hex(b"x") == X_DIGEST


def test_sha256_text_hex_encodes_utf8() -> None:
    assert hashing.sha256_text_hex("x") == X_DIGEST
    assert hashing.sha256_text_hex("é") == hashing.sha256_hex("é".encode())
