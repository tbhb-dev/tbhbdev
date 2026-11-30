# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Exercise the GitHub polling hook's payload contracts."""

import io
import json
import sys
from typing import TYPE_CHECKING

import pytest

from tbhbdev.alpha.guard.gh_poll import command as guard
from tbhbdev.alpha.guard.gh_poll.decision import POLL_REASON
from tbhbdev.alpha.guard.gh_poll.token import UNSET_REASON
from tbhbdev.alpha.guard.git_hooks import PUSH_REASON

if TYPE_CHECKING:
    from collections.abc import Mapping

TOKEN = "OP_SERVICE_" + "ACCOUNT_TOKEN"


@pytest.mark.parametrize("agy", [False, True])
@pytest.mark.parametrize(
    ("command", "reason"),
    [("gh run list", POLL_REASON), (f"unset {TOKEN}", UNSET_REASON)],
)
def test_hook_contract(
    command: str,
    reason: str,
    *,
    agy: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = (
        {"toolCall": {"args": {"CommandLine": command}}}
        if agy
        else {"tool_input": {"command": command}}
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert guard.main() == 0
    output = json.loads(capsys.readouterr().out)
    if agy:
        assert output == {"decision": "deny", "reason": reason}
    else:
        assert output == {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }


@pytest.mark.parametrize(
    "payload",
    ["invalid", "[]", "{}", '{"tool_input":{"command":"true"}}', ""],
)
def test_hook_allows_unreadable_or_allowed_input(
    payload: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
    assert guard.main() == 0
    assert capsys.readouterr() == ("", "")


def test_hook_crashes_fail_open(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def crash(_text: str) -> None:
        raise RuntimeError

    monkeypatch.setattr(guard, "read_hook_stdin", lambda: {"tool_input": {}})
    monkeypatch.setattr(guard, "inspect", crash)
    assert guard.main() == 0
    assert capsys.readouterr() == ("", "")


def test_deep_nesting_fails_open(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    command = "eval " * 5000 + "gh run list"
    payload = json.dumps({"tool_input": {"command": command}})
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
    assert guard.main() == 0
    assert capsys.readouterr() == ("", "")


def test_poll_hook_denies_bypass(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = {"tool_input": {"command": "git commit --no-verify -m x"}}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert guard.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_poll_hook_denies_force_push(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = {"tool_input": {"command": "git push --force origin topic"}}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert guard.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert out["hookSpecificOutput"]["permissionDecisionReason"] == PUSH_REASON


@pytest.mark.parametrize(
    ("payload", "name"),
    [
        ({"tool_name": "Bash", "tool_input": {"command": "gh run list"}}, "Bash"),
        (
            {
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "gh run list"},
                }
            },
            "run_command",
        ),
    ],
)
def test_refusal_record_names_the_tool(
    payload: dict[str, object], name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHB_TELEMETRY_ENDPOINT", "http://collector")
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    bodies: list[str] = []

    def stub(_endpoint: str | None, _keys: Mapping[str, str], body: str) -> None:
        bodies.append(body)

    monkeypatch.setattr("tbhbdev.run_telemetry.records.send", stub)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert guard.main() == 0
    assert [json.loads(body)["tool"] for body in bodies] == [name]


@pytest.mark.parametrize(
    ("command", "rule"),
    [
        ("gh run list", "gh-poll"),
        (f"unset {TOKEN}", "unset-service-token"),
        ("git push --force", "git-force-push"),
        ("git commit --no-verify", "git-hooks"),
    ],
)
def test_refusal_record_names_the_rule(
    command: str, rule: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[str, str]] = []

    def stub(rule: str, _tool: str, hook: str) -> None:
        sent.append((rule, hook))

    monkeypatch.setattr("tbhbdev.guard.payload.send_refusal", stub)
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert guard.main() == 0
    assert sent == [(rule, "guard-gh-poll")]
