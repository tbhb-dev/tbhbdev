# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""How far a host's accounts and tools are from what the settings expect."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tbhbdev.agent.model import Host

EXPECTED_TOOLS = ("git", "gh", "jq", "ssh", "gitleaks")


def account_drift(host: Host, shells: Mapping[str, str]) -> list[str]:
    """One line for each account that is missing or has another login shell.

    SHELLS maps each account the host has to its login shell's name.
    """
    return [
        f"{name}: {shells.get(name, 'missing')}, expected {host.shell}"
        for name in host.accounts
        if shells.get(name) != host.shell
    ]


def missing_tools(found: Mapping[str, str | None]) -> list[str]:
    """The expected tools that FOUND, a map of name to path, has no path for."""
    return [name for name in EXPECTED_TOOLS if not found.get(name)]
