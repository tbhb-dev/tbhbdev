"""The private scan config is read from its secret source and checked."""

import hashlib

import pytest

from tbhbdev.scan_config import source
from tbhbdev.secrets_connect import SecretsError

TEXT = '[[rules]]\nid = "tbhb-private-canary"\n\n[[rules]]\nid = "other"\n'


def test_load_returns_the_text_its_hash_and_its_rule_count() -> None:
    seen: list[str] = []

    def read(reference: str) -> str:
        seen.append(reference)
        return TEXT

    got = source.load("vault/item/scan", read)

    assert seen == ["vault/item/scan"]
    assert got == source.ScanConfig(TEXT, hashlib.sha256(TEXT.encode()).hexdigest(), 2)


@pytest.mark.parametrize("error", [SecretsError, OSError, ValueError])
def test_a_failing_client_refuses(error: type[Exception]) -> None:
    def read(_reference: str) -> str:
        raise error

    with pytest.raises(ValueError, match="cannot read the private scan config"):
        source.load("vault/item/scan", read)


@pytest.mark.parametrize("text", ["", '[[rules]]\nid = "other"\n', "not toml ["])
def test_a_text_without_the_canary_refuses(text: str) -> None:
    with pytest.raises(ValueError, match="private scan config"):
        source.load("vault/item/scan", lambda _reference: text)


def test_public_config_extends_the_repository_config_and_has_no_rules() -> None:
    got = source.public()
    assert got.text == '[extend]\npath = ".gitleaks.toml"\n'
    assert got.sha256 == hashlib.sha256(got.text.encode()).hexdigest()
    assert got.rules == 0
