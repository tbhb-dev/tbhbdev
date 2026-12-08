# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Exercise the script hook's input and output contracts."""

import json
from typing import TYPE_CHECKING

import pytest
from unit.guard.scripts.fixtures import bash, outside, patch_text, tool

from tbhbdev.guard.scripts.paths import TMP_ROOT

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

from tbhbdev.guard.scripts import command as guard


def test_a_missing_home_fails_open(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("HOME", raising=False)
    payload = json.dumps(tool(home, "Write", file_path=f"{TMP_ROOT}/a.sh"))
    mocker.patch("sys.stdin.read", autospec=True, return_value=payload)
    assert guard.main() == 0
    assert capsys.readouterr() == ("", "")


def run_hook(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    home: Path,
    payload: object,
    *,
    temp_dir: str | None = None,
) -> int:
    monkeypatch.setenv("HOME", str(home))
    if temp_dir is None:
        monkeypatch.delenv("TMPDIR", raising=False)
    else:
        monkeypatch.setenv("TMPDIR", temp_dir)
    mocker.patch("sys.stdin.read", autospec=True, return_value=json.dumps(payload))
    return guard.main()


@pytest.mark.parametrize("agy", [False, True])
def test_hook_contract(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    *,
    agy: bool,
) -> None:
    command = "echo x > ~/.cache/a.sh"
    payload = (
        {"toolCall": {"name": "run_command", "args": {"CommandLine": command}}}
        if agy
        else bash(home, command)
    )
    assert run_hook(monkeypatch, mocker, home, payload) == 0
    output = json.loads(capsys.readouterr().out)
    reason = outside(home / ".cache" / "a.sh")
    if agy:
        assert output == {"decision": "deny", "reason": reason}
    else:
        assert list(output) == ["hookSpecificOutput"]
        inner = output["hookSpecificOutput"]
        assert inner["hookEventName"] == "PreToolUse"
        assert inner["permissionDecision"] == "deny"
        assert inner["permissionDecisionReason"] == reason


def test_hook_contract_for_an_agy_write_file(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = {"toolCall": {"name": "write_file", "args": {"Path": "~/.cache/a.sh"}}}
    assert run_hook(monkeypatch, mocker, home, payload) == 0
    output = json.loads(capsys.readouterr().out)
    assert output == {"decision": "deny", "reason": outside(home / ".cache" / "a.sh")}


def test_hook_contract_for_a_codex_patch(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = tool(
        home, "apply_patch", command=patch_text("*** Add File: ~/.cache/a.sh", "+x")
    )
    assert run_hook(monkeypatch, mocker, home, payload) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_hook_allows_a_run_scoped_temporary_directory(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = tool(home, "Write", file_path=f"{TMP_ROOT}/run-1/a.sh")
    assert (
        run_hook(monkeypatch, mocker, home, payload, temp_dir=f"{TMP_ROOT}/run-1") == 0
    )
    assert capsys.readouterr() == ("", "")


def test_hook_denies_that_path_without_the_environment(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = tool(home, "Write", file_path=f"{TMP_ROOT}/run-1/a.sh")
    assert run_hook(monkeypatch, mocker, home, payload) == 0
    assert "deny" in capsys.readouterr().out


@pytest.mark.parametrize(
    "payload",
    ["invalid", "[]", "{}", '{"tool_input":{"command":"true"}}', ""],
)
def test_hook_allows_unreadable_or_allowed_input(
    payload: str,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("HOME", str(home))
    mocker.patch("sys.stdin.read", autospec=True, return_value=payload)
    status = guard.main()
    assert (status, capsys.readouterr().out) == (0, "")


def test_hook_crashes_fail_open(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    mocker.patch.object(guard, "first_refusal", autospec=True, side_effect=RuntimeError)
    mocker.patch("sys.stdin.read", autospec=True, return_value='{"tool_input": {}}')
    status = guard.main()
    assert (status, capsys.readouterr().out) == (0, "")


def test_deep_nesting_fails_open(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    command = "eval " * 1000 + "echo > ~/.cache/a.sh"
    assert run_hook(monkeypatch, mocker, home, bash(home, command)) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("name", ["Edit", "Bash"])
def test_refusal_record_names_the_tool(
    home: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, name: str
) -> None:
    send_refusal = mocker.patch(
        "tbhbdev.guard.scripts.command.send_refusal", autospec=True
    )
    payload = (
        bash(home, "echo x > ~/.cache/a.sh")
        if name == "Bash"
        else tool(home, name, file_path=f"{TMP_ROOT}/a.sh")
    )
    assert run_hook(monkeypatch, mocker, home, payload) == 0
    send_refusal.assert_called_once_with("script-location", name, "guard-scripts")
