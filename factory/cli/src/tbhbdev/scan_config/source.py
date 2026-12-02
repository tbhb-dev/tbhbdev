"""Read the private scan config from its secret source."""

import hashlib
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from tbhbdev.guard import secret_scan
from tbhbdev.secrets_connect import SecretsError

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(frozen=True)
class ScanConfig:
    """The config's text with the only two facts a run record keeps of it."""

    text: str
    sha256: str
    rules: int


def public() -> ScanConfig:
    """The repository's own public scan config, which has no private rules."""
    text = f'[extend]\npath = "{secret_scan.GITLEAKS_EXTENDS}"\n'
    return ScanConfig(text, hashlib.sha256(text.encode()).hexdigest(), 0)


def load(reference: str, read: Callable[[str], str]) -> ScanConfig:
    """The private scan config that READ returns for REFERENCE.

    Raises:
        ValueError: The read failed, or the text isn't a scan config with the
            canary rule. The message never holds the text.
    """
    try:
        text = read(reference)
        rules = tomllib.loads(text).get("rules", [])
    except SecretsError, OSError, ValueError:
        message = f"cannot read the private scan config {reference}"
        raise ValueError(message) from None
    if not secret_scan.CANARY.search(text):
        message = (
            f"the private scan config {reference} has no "
            f"{secret_scan.GITLEAKS_CANARY} rule"
        )
        raise ValueError(message)
    return ScanConfig(text, hashlib.sha256(text.encode()).hexdigest(), len(rules))
