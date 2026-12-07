# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""GitHub App JWT signing and key file handling."""

import base64
import json
import re
import subprocess
from pathlib import Path

import pytest
from integration.gh_app.fakes import (
    APP_ID,
    BEGIN,
    END,
    NOW,
    Key,
    block_network,
    mode,
)

from tbhbdev.agent import host_tools
from tbhbdev.gh_app import runtime as gh_app_runtime
from tbhbdev.gh_app import signing as gh_app_signing

_disable_network = pytest.fixture(autouse=True)(block_network)


def test_rebuild_pem_refolds_a_flattened_key() -> None:
    body = "A" * 64 + "B" * 64 + "C" * 3
    flat = f"{BEGIN} {body[:50]}  {body[50:]} \n{END}"
    assert gh_app_signing.rebuild_pem(flat) == (
        f"{BEGIN}\n{'A' * 64}\n{'B' * 64}\nCCC\n{END}\n"
    )


def test_rebuild_pem_keeps_a_proper_key_and_the_label(rsa: Key) -> None:
    assert gh_app_signing.rebuild_pem(rsa.pem) == rsa.pem
    flat = rsa.pem.replace("\n", " ")
    assert gh_app_signing.rebuild_pem(flat) == rsa.pem


def test_rebuild_pem_leaves_other_text_to_openssl() -> None:
    assert gh_app_signing.rebuild_pem("not a key") == "not a key"
    assert gh_app_signing.rebuild_pem("-----BEGIN A-----x-----END B-----") == (
        "-----BEGIN A-----x-----END B-----"
    )


def decode(part: str) -> object:
    assert "=" not in part
    assert re.fullmatch(r"[A-Za-z0-9_-]*", part)
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def test_signing_input() -> None:
    header, payload = gh_app_signing.signing_input("123", NOW).decode().split(".")
    assert decode(header) == {"alg": "RS256", "typ": "JWT"}
    assert decode(payload) == {"iat": NOW - 60, "exp": NOW + 540, "iss": "123"}
    raw = gh_app_signing.signing_input("123", NOW).decode().split(".")
    assert base64.urlsafe_b64decode(raw[0] + "==") == b'{"alg":"RS256","typ":"JWT"}'
    assert base64.urlsafe_b64decode(raw[1] + "==") == (
        f'{{"iat":{NOW - 60},"exp":{NOW + 540},"iss":"123"}}'.encode()
    )


def test_b64url_drops_padding_and_uses_the_url_alphabet() -> None:
    assert gh_app_signing.b64url(b"\xfb\xff") == "-_8"
    assert gh_app_signing.b64url(b"a") == "YQ"
    assert gh_app_signing.b64url(b"\x00\x00\x17") == "AAA" + "X"
    assert gh_app_signing.b64url(b"") == ""


RSA_TEXT = (
    b"Private-Key: (2048 bit, 2 primes)\nmodulus:\n    00:aa\npublicExponent: 65537\n"
)


@pytest.mark.parametrize(
    ("text", "rsa_key"),
    [
        (RSA_TEXT, True),
        (b"RSA " + RSA_TEXT, True),
        (b"Private-Key: (256 bit)\npriv:\n    01\nmodulus:\n", True),
        (b"Private-Key: (256 bit)\npriv:\n    01\npub:\n    04\n", False),
        (b"Private-Key: (2048 bit)\nP:\n    01\nGenerator: 2\n", False),
        (b"Public-Key: (2048 bit)\nmodulus:\n    00\n", False),
        (b"x\n" + RSA_TEXT, False),
        (b" " + RSA_TEXT, False),
        (b"Private-Key: (256 bit)\npriv:\n  modulus:\n", False),
        (b"Private-Key: (256 bit)\nthe modulus:\n", False),
        (b"Private-Key:(2048 bit)\nmodulus:\n", False),
        (b"", False),
    ],
)
def test_is_rsa(text: bytes, rsa_key: bool) -> None:
    assert gh_app_signing.is_rsa(text) is rsa_key


def verify(jwt: str, key: Key, tmp_path: Path) -> subprocess.CompletedProcess[bytes]:
    head, payload, signature = jwt.split(".")
    data = tmp_path / "data"
    sig = tmp_path / "sig"
    data.write_text(f"{head}.{payload}")
    sig.write_bytes(base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)))
    return subprocess.run(
        [
            "openssl",
            "dgst",
            "-sha256",
            "-verify",
            str(key.public),
            "-signature",
            str(sig),
            str(data),
        ],
        capture_output=True,
        check=False,
    )


def signing_env(
    tmp_path: Path, openssl: gh_app_runtime.OpenSSL = gh_app_runtime.run_openssl
) -> gh_app_runtime.Env:
    return gh_app_runtime.Env(
        tmp_path / "state",
        lambda: NOW,
        lambda: pytest.fail("signing reads no vault"),
        openssl,
    )


def test_the_jwt_is_a_real_rs256_signature(tmp_path: Path, rsa: Key) -> None:
    jwt = gh_app_signing.sign(signing_env(tmp_path), APP_ID, rsa.pem)
    head, payload, signature = jwt.split(".")
    assert decode(head) == {"alg": "RS256", "typ": "JWT"}
    assert decode(payload) == {"iat": NOW - 60, "exp": NOW + 540, "iss": APP_ID}
    assert verify(jwt, rsa, tmp_path).returncode == 0
    assert verify(f"{head}x.{payload}.{signature}", rsa, tmp_path).returncode != 0


def test_the_key_never_reaches_argv_and_its_file_is_private_and_gone(
    tmp_path: Path, rsa: Key
) -> None:
    calls: list[list[str]] = []
    keyfiles: list[Path] = []

    def spy(
        argv: list[str], data: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        keyfile = Path(argv[argv.index("-in") + 1] if "-in" in argv else argv[-1])
        keyfiles.append(keyfile)
        assert mode(keyfile) == 0o600
        assert mode(keyfile.parent) == 0o700
        assert keyfile.read_text() == rsa.pem
        assert rsa.body[:30] not in " ".join(argv)
        assert rsa.body[:30].encode() not in (data or b"")
        calls.append(argv)
        return gh_app_runtime.run_openssl(argv, data)

    gh_app_signing.sign(signing_env(tmp_path, spy), APP_ID, rsa.pem)
    assert [argv[:2] for argv in calls] == [["pkey", "-in"], ["dgst", "-sha256"]]
    assert calls[0][3:] == ["-noout", "-text"]
    assert calls[1][2] == "-sign"
    assert len({k.parent for k in keyfiles}) == 1
    assert not keyfiles[0].parent.exists()


def test_the_key_file_is_gone_after_a_parse_failure(tmp_path: Path) -> None:
    seen: list[Path] = []

    def spy(
        argv: list[str], data: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        seen.append(Path(argv[2]))
        return gh_app_runtime.run_openssl(argv, data)

    with pytest.raises(
        gh_app_runtime.GitHubAppError, match="private_key does not parse"
    ):
        gh_app_signing.sign(signing_env(tmp_path, spy), APP_ID, "not a key")
    assert not seen[0].parent.exists()


@pytest.mark.parametrize(("returncode", "stdout"), [(1, b"sig"), (0, b"")])
def test_a_failed_signature_is_an_error(
    tmp_path: Path, rsa: Key, returncode: int, stdout: bytes
) -> None:
    def fake(
        argv: list[str], _data: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        if argv[0] == "pkey":
            return subprocess.CompletedProcess(argv, 0, RSA_TEXT, b"")
        return subprocess.CompletedProcess(argv, returncode, stdout, b"")

    with pytest.raises(gh_app_runtime.GitHubAppError, match="cannot sign the JWT"):
        gh_app_signing.sign(signing_env(tmp_path, fake), APP_ID, rsa.pem)


def test_openssl_missing_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, rsa: Key
) -> None:
    monkeypatch.setattr(host_tools, "search", lambda: str(tmp_path))
    with pytest.raises(gh_app_runtime.GitHubAppError, match="openssl isn't installed"):
        gh_app_signing.sign(signing_env(tmp_path), APP_ID, rsa.pem)


def test_an_ec_key_is_refused_before_any_signature(tmp_path: Path, ec_key: Key) -> None:
    assert ec_key.pem.startswith("-----BEGIN " + "PRIVATE KEY-----")
    calls: list[str] = []

    def spy(
        argv: list[str], data: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        calls.append(argv[0])
        return gh_app_runtime.run_openssl(argv, data)

    with pytest.raises(gh_app_runtime.GitHubAppError, match="not an RSA key") as caught:
        gh_app_signing.sign(signing_env(tmp_path, spy), APP_ID, ec_key.pem)
    assert calls == ["pkey"]
    assert ec_key.body[:30] not in str(caught.value)


def test_a_flattened_key_is_rebuilt_before_signing(tmp_path: Path, rsa: Key) -> None:
    key = gh_app_signing.rebuild_pem(rsa.pem.replace("\n", " "))
    jwt = gh_app_signing.sign(signing_env(tmp_path), APP_ID, key)
    assert verify(jwt, rsa, tmp_path).returncode == 0
