# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for identity claude matching."""

import pytest

from tbhbdev.identity import records
from tbhbdev.identity.claude import matching as claude_matching
from tbhbdev.identity.commands import cmd_hashes
from tbhbdev.identity.records import AttributionError
lazy from tbhbdev.support.json import JSON


def test_defaults_for_missing_fields() -> None:
    assert records.rec_ts({}) == 0
    assert records.rec_ts({"ts": 5}) == 5
    assert claude_matching.rec_hashes({}) == set()
    assert claude_matching.rec_hashes({"cmd": ["a", "b"]}) == {"a", "b"}


def test_matching_prefers_an_exact_agent_and_refuses_an_unresolved_child() -> None:
    records: list[JSON] = [
        {"agent": "child", "cmd": cmd_hashes("git commit -m test")},
        {"agent": None, "cmd": cmd_hashes("git status")},
    ]
    assert (
        claude_matching.agent_for_commands(records, ["sh -c eval 'git commit -m test'"])
        == "child"
    )
    assert (
        claude_matching.agent_for_commands(records, ["sh -c eval 'git status'"]) is None
    )
    with pytest.raises(AttributionError, match="Attribution couldn't be resolved"):
        claude_matching.agent_for_commands(records, ["sh -c eval 'git add file'"])


def test_a_background_task_matches_its_record_without_a_command_line() -> None:
    # After `exec`, no ancestor carries the command's text, only its task file.
    records: list[JSON] = [
        {"agent": None, "cmd": cmd_hashes("exec push.sh"), "task": "b1"},
        {"agent": "child", "cmd": cmd_hashes("sleep 9")},
    ]
    lines = ["python -m tbhbdev pr create", "/bin/bash /x/push.sh", "claude"]
    assert claude_matching.agent_for_commands(records, lines, ["b1"]) is None
    with pytest.raises(AttributionError):
        claude_matching.agent_for_commands(records, lines)
    with pytest.raises(AttributionError):
        claude_matching.agent_for_commands(records, lines, ["b2"])


def test_a_task_and_a_command_naming_two_agents_are_refused() -> None:
    records: list[JSON] = [
        {"agent": None, "cmd": cmd_hashes("make"), "task": "b1"},
        {"agent": "child", "cmd": cmd_hashes("make")},
    ]
    with pytest.raises(AttributionError):
        claude_matching.agent_for_commands(records, ["sh -c eval 'make'"], ["b1"])
