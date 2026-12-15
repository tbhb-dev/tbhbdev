# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Tests for the gh configuration environment guard."""

import io
import json
import os
import sys
from typing import TYPE_CHECKING

import pytest

import tbhbdev.guard.gh_config_dir as guard
from tbhbdev.testing.fixtures.stub_fixtures import stubs as stubs  # noqa: PLC0414

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tbhbdev.testing.fixtures.stub_fixtures import Stubs


@pytest.mark.parametrize("value", [None, "", "/nonexistent/gh-config", " "])
@pytest.mark.parametrize(
    "command",
    [
        "gh",
        "gh --version",
        "gh auth status",
        "gh api user | cat",
        "printf x | gh api user",
        "true && gh pr view 1",
        "/usr/bin/gh issue list",
        "env gh api user",
        "bash -c 'gh api user'",
        "echo $(gh api user)",
    ],
)
@pytest.mark.parametrize("agy", [False, True])
def test_hook_contract(
    value: str | None,
    command: str,
    *,
    agy: bool,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mocker.patch.dict(os.environ)
    if value is None:
        os.environ.pop("GH_CONFIG_DIR", None)
    else:
        os.environ["GH_CONFIG_DIR"] = value
    if agy:
        stdin = json.dumps({"toolCall": {"args": {"CommandLine": command}}})
    else:
        stdin = json.dumps({"tool_input": {"command": command}})
    mocker.patch.dict(vars(sys), {"stdin": io.StringIO(stdin)})
    assert guard.main() == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    if value:
        assert captured.out == ""
    elif agy:
        assert json.loads(captured.out) == {"decision": "deny", "reason": guard.REASON}
    else:
        assert json.loads(captured.out) == {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": guard.REASON,
            }
        }


@pytest.mark.parametrize(
    "command", ["git status", "echo gh", "echo 'gh api user'", "", "gh-other"]
)
def test_non_gh_commands_pass(
    command: str,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("GH_CONFIG_DIR", raising=False)
    payload = {"tool_input": {"command": command}}
    mocker.patch.dict(vars(sys), {"stdin": io.StringIO(json.dumps(payload))})
    assert guard.main() == 0
    assert capsys.readouterr() == ("", "")


def test_reason_names_the_variable() -> None:
    assert "GH_CONFIG_DIR" in guard.REASON


@pytest.mark.parametrize("value", ["", "/nonexistent/gh-config"])
def test_hook_never_runs_gh(
    value: str,
    stubs: Stubs,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("GH_CONFIG_DIR", value)
    payload = {"tool_input": {"command": "gh auth status"}}
    mocker.patch.dict(vars(sys), {"stdin": io.StringIO(json.dumps(payload))})
    assert guard.main() == 0
    assert bool(capsys.readouterr().out) is (not value)
    assert stubs.calls() == []


@pytest.mark.parametrize("payload", ["", "{bad", "[]", "{}"])
def test_bad_stdin_passes(
    payload: str,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mocker.patch.dict(vars(sys), {"stdin": io.StringIO(payload)})
    assert guard.main() == 0
    assert capsys.readouterr() == ("", "")


def test_hook_crashes_fail_open(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    def crash() -> None:
        raise RuntimeError

    mocker.patch.object(guard, "read_hook_stdin", autospec=True, side_effect=crash)
    assert guard.main() == 0
    assert capsys.readouterr() == ("", "")


OWN = "/home/agent/.config/gh-agent"


def run(command: str, own: str | None) -> str | None:
    """The deny reason for the supplied configuration."""
    return guard.verdict(command, own or "", "/home/agent")


@pytest.mark.parametrize(
    "command",
    [
        "GH_CONFIG_DIR= gh api user",
        'GH_CONFIG_DIR="" gh api user',
        "env -u GH_CONFIG_DIR gh api user",
        "env --unset GH_CONFIG_DIR gh api user",
        "env --unset=GH_CONFIG_DIR gh api user",
        "unset GH_CONFIG_DIR; gh api user",
        "GH_CONFIG_DIR=$HOME/.config/gh gh api user",  # gitleaks:allow
        "GH_CONFIG_DIR=~/.config/gh gh api user",  # gitleaks:allow
        "export GH_CONFIG_DIR=/home/agent/.config/gh; gh api user",  # gitleaks:allow
        "export GH_CONFIG_DIR; gh api user",
        "declare -x GH_CONFIG_DIR=/elsewhere; gh api user",
        "env GH_CONFIG_DIR=/elsewhere gh api user",
        "env -i gh api user",
        "env - gh api user",
        "bash -c 'GH_CONFIG_DIR= gh api user'",
        "GH_CONFIG_DIR=/elsewhere true",
        "GH_CONFIG_DIR=$HOME/.config/gh; gh api user",  # gitleaks:allow
        "GH_CONFIG_DIR=$HOME/.config/gh && gh api user",  # gitleaks:allow
        "GH_CONFIG_DIR=$HOME/.config/gh\ngh api user",  # gitleaks:allow
        "GH_CONFIG_DIR=; gh api user",
        "GH_CONFIG_DIR+=/../../../x/.config/gh gh api user",  # gitleaks:allow
        "GH_CONFIG_DIR+=/../x; gh api user",
        "FOO=1 GH_CONFIG_DIR+=/x gh api user",
        "env GH_CONFIG_DIR+=/x gh api user",
        "if true; then GH_CONFIG_DIR=/x; fi; gh api user",
        "bash -c 'GH_CONFIG_DIR=/x; gh api user'",
        "eval 'GH_CONFIG_DIR=/x; gh api user'",
    ],
)
def test_changing_the_variable_is_denied(command: str) -> None:
    assert run(command, OWN) == guard.REASON_OVERRIDE


@pytest.mark.parametrize(
    "command",
    [
        "GH_CONFIG_DIR=$HOME/.config/gh-agent gh api user",  # gitleaks:allow
        "GH_CONFIG_DIR=/home/agent/.config/gh-agent/ gh api user",
        "GH_CONFIG_DIR=~/.config/gh-agent gh api user",  # gitleaks:allow
        "GH_CONFIG_DIR=$GH_CONFIG_DIR gh api user",
        "GH_CONFIG_DIR=${GH_CONFIG_DIR} gh api user",
        "export GH_CONFIG_DIR=$HOME/.config/gh-agent; gh api user",  # gitleaks:allow
        "echo $GH_CONFIG_DIR",
        "grep GH_CONFIG_DIR README.md",
        "grep GH_CONFIG_DIR=x README.md",
        "env FOO=1 gh api user",
        "env --unset=PATH true",
        "FOO=1; gh api user",
        "GH_CONFIG_DIR=$GH_CONFIG_DIR; gh api user",
        "bash -c 'FOO=1; true'",
    ],
)
def test_the_agent_config_dir_and_mentions_pass(command: str) -> None:
    assert run(command, OWN) is None


def test_a_gh_call_without_the_variable_in_the_hook_environment_is_denied() -> None:
    assert run("gh api user", None) == guard.REASON
    assert run("GH_CONFIG_DIR=/x gh api user", None) == (guard.REASON_OVERRIDE)


def test_refusals_name_their_rules(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sent: list[tuple[str, str]] = []

    def stub(rule: str, _tool: str, hook: str) -> None:
        sent.append((rule, hook))

    mocker.patch(
        "tbhbdev.guard.gh_config_dir.send_refusal", autospec=True, side_effect=stub
    )
    for command, own in [("gh api user", ""), ("GH_CONFIG_DIR=/x gh api user", "/own")]:
        monkeypatch.setenv("GH_CONFIG_DIR", own)
        stdin = json.dumps({"tool_input": {"command": command}})
        mocker.patch.dict(vars(sys), {"stdin": io.StringIO(stdin)})
        assert guard.main() == 0
        capsys.readouterr()
    assert sent == [
        ("gh-config-dir-unset", "guard-gh-config-dir"),
        ("gh-config-dir-override", "guard-gh-config-dir"),
    ]
