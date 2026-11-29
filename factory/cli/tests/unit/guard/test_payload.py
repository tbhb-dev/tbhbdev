# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Exercise the harness payload and denial shapes."""

import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev.guard.payload import Refusal, command_of, decision, tool_of

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tbhbdev.repo.location import Json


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
    assert decision("blocked", rule="unnamed", tool="Bash", antigravity=True) == {
        "decision": "deny",
        "reason": "blocked",
    }
    assert decision("blocked", rule="unnamed", tool="Bash", antigravity=False) == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "blocked",
        }
    }


def test_denial_sends_one_refusal_without_the_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector")
    bodies: list[str] = []

    def stub(_endpoint: str | None, _keys: Mapping[str, str], body: str) -> None:
        bodies.append(body)

    monkeypatch.setattr("tbhbdev.run_telemetry.records.send", stub)

    decision("secret text", rule="no-force-push", tool="Bash", antigravity=False)

    [body] = bodies
    assert json.loads(body) == {
        "event": "refusal",
        "rule": "no-force-push",
        "tool": "Bash",
    }
    assert "secret text" not in body


def test_send_failure_keeps_the_denial(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector")

    def unreachable(*_args: object, **_kwargs: object) -> None:
        raise OSError

    monkeypatch.setattr("httpx2.post", unreachable)

    assert decision("blocked", rule="unnamed", tool="Bash", antigravity=True) == {
        "decision": "deny",
        "reason": "blocked",
    }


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
