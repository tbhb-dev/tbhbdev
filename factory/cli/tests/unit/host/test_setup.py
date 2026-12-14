# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the account and tool drift of a host."""

from tbhbdev.agent.model import OS, Host
from tbhbdev.host import setup

HOST = Host("box", OS.LINUX, "zsh", "a", ("a", "b"))
TOOLS = dict.fromkeys(setup.EXPECTED_TOOLS, "/bin/tool")


def test_a_missing_tool_and_a_changed_account_entry_are_both_found() -> None:
    drift = setup.account_drift(HOST, {"a": "zsh", "b": "bash"})
    missing = setup.missing_tools({**TOOLS, "jq": None})
    assert drift == ["b: bash, expected zsh"]
    assert missing == ["jq"]


def test_a_host_set_up_as_expected_has_no_drift() -> None:
    assert setup.account_drift(HOST, {"a": "zsh", "b": "zsh"}) == []
    assert setup.missing_tools(TOOLS) == []


def test_an_account_the_host_lacks_drifts_as_missing() -> None:
    assert setup.account_drift(HOST, {"a": "zsh"}) == ["b: missing, expected zsh"]


def test_expected_tools_include_gitleaks() -> None:
    assert "gitleaks" in setup.EXPECTED_TOOLS
    assert setup.missing_tools({**TOOLS, "gitleaks": None}) == ["gitleaks"]
