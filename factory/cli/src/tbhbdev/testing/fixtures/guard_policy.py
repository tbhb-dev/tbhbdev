# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Secret-scan policy fixtures for guard tests."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


# A stand-in for the host's private gitleaks config: it extends the committed
# config and defines the canary rule that marks it as the private one.
PRIVATE_CONFIG = """[extend]
path = ".gitleaks.toml"

[[rules]]
id = "tbhb-private-canary"
description = "Test canary"
regex = '''test-canary-[0-9a-f]{16}'''
"""

# One repository rule, which no scan keeps, and one host rule, which a scan of a
# private repository drops.
RULES_BEYOND_ONE = """
[[rules]]
id = "private-repo-1"
regex = '''repo-x'''

[[rules]]
id = "tailnet-host-1"
regex = '''host-x'''
"""


def write_private_config(home: Path, text: str = PRIVATE_CONFIG) -> Path:
    """Write the private gitleaks config under HOME and return its path."""
    path = home / ".config" / "gitleaks" / "private.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path
