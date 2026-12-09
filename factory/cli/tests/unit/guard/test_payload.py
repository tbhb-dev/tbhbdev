# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Exercise the harness payload and denial shapes."""

import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev.guard.payload import Refusal, command_of, decision, deny, tool_of

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pytest_mock import MockerFixture

    from tbhbdev.support.hook_input import Json


def test_command_payloads() -> None:
    assert command_of({"tool_input": {"command": "git status"}}) == (
        "git status",
        False,
    )
    assert command_of({"toolCall": {"args": {"CommandLine": "gh pr view"}}}) == (
        "gh pr view",
        True,
    )
    assert command_of({"toolCall": {"args": "not an object"}}) == ("", True)


def test_denial_payloads() -> None:
    assert decision("blocked", antigravity=True) == {
        "decision": "deny",
        "reason": "blocked",
    }
    assert decision("blocked", antigravity=False) == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "blocked",
        }
    }


def test_denial_sends_no_record(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector")
    sent: list[str] = []

    def stub(_endpoint: str | None, _keys: Mapping[str, str], body: str) -> None:
        sent.append(body)

    mocker.patch("tbhbdev.run_telemetry.records.send", autospec=True, side_effect=stub)

    assert decision("blocked", antigravity=True) == {
        "decision": "deny",
        "reason": "blocked",
    }
    assert json.loads(deny(Refusal("a-rule", "blocked"), antigravity=True)) == {
        "decision": "deny",
        "reason": "blocked",
    }
    assert sent == []


def test_tool_names() -> None:
    assert tool_of({"tool_name": "Edit"}) == "Edit"
    assert tool_of({"tool_name": "apply_patch", "tool_input": {}}) == "apply_patch"
    assert tool_of({"toolCall": {"name": "run_command"}}) == "run_command"
    assert tool_of({"toolName": "write_file"}) == "write_file"


@pytest.mark.parametrize(
    "data", [{}, {"tool_name": ""}, {"tool_name": 3}, {"toolCall": "x"}]
)
def test_tool_name_missing_is_unknown(data: Json) -> None:
    assert tool_of(data) == "unknown"


def test_refusal_is_its_message_with_a_rule() -> None:
    refusal = Refusal("a-rule", "blocked")
    assert refusal == "blocked"
    assert refusal.rule == "a-rule"
    assert f"{refusal}!" == "blocked!"
