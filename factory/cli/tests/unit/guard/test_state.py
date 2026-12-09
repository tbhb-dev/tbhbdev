# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Exercise the state hook's session rule and sign-off handling."""

import io
import json
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

from tbhbdev.guard import state

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

TRAILER_MESSAGE = (
    "state-guard: agent commits carry no Signed-off-by or Co-authored-by "
    "trailer and no -s or --signoff. Remove it.\n"
)


type Result = tuple[int, str, str]


type Runner = Callable[[object], Result]


@pytest.fixture
def run(
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> Runner:
    def call(data: object) -> Result:
        mocker.patch.dict(vars(sys), {"stdin": io.StringIO(json.dumps(data))})
        status = state.main()
        out = capsys.readouterr()
        return status, out.out, out.err

    return call


def bash(command: str) -> dict[str, object]:
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }


@pytest.mark.parametrize("text", [None, "", "[other]\nkey = 1\n"])
def test_the_commit_check_runs_without_config(
    config_file: Path, run: Runner, text: str | None
) -> None:
    config_file.unlink(missing_ok=True)
    if text is not None:
        config_file.write_text(text)
    assert run(bash("git commit -s -m x")) == (2, "", TRAILER_MESSAGE)


def test_an_invalid_config_allows_and_says_why(config_file: Path, run: Runner) -> None:
    config_file.write_text('[harness]\nrule = ""\n')
    status, out, err = run({"hook_event_name": "SessionStart"})
    assert (status, out) == (0, "")
    assert err.startswith("state-guard: ignoring the config: ")
    assert "[harness] rule must be a non-empty string" in err


def test_a_crash_allows(run: Runner, mocker: MockerFixture) -> None:
    def boom(_data: object) -> int:
        raise RuntimeError

    mocker.patch.object(state, "run", autospec=True, side_effect=boom)
    assert run(bash("git status")) == (0, "", "")


def test_session_start_prints_the_rule(config_file: Path, run: Runner) -> None:
    config_file.write_text('[harness]\nrule = "Example rule: claims carry evidence."\n')
    assert run({"hook_event_name": "SessionStart"}) == (
        0,
        "Example rule: claims carry evidence.\n",
        "",
    )


def test_session_start_without_a_rule_prints_nothing(
    config_file: Path, run: Runner
) -> None:
    config_file.write_text("[harness]\n")
    assert run({"hook_event_name": "SessionStart"}) == (0, "", "")


def test_other_tools_and_odd_inputs_pass(run: Runner) -> None:
    for data in (
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Read",
            "tool_input": dict[str, object](),
        },
        {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": None},
        dict[str, object](),
    ):
        assert run(data) == (0, "", "")


def test_the_signoff_check_and_session_start_run_outside_a_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Runner
) -> None:
    monkeypatch.chdir(tmp_path)
    assert run(bash("git commit -s")) == (2, "", TRAILER_MESSAGE)
    assert run({"hook_event_name": "SessionStart"}) == (0, "", "")


def test_the_trailer_refusal_names_its_rule(run: Runner, mocker: MockerFixture) -> None:
    sent: list[tuple[str, str, str]] = []

    def stub(rule: str, tool: str, hook: str) -> None:
        sent.append((rule, tool, hook))

    mocker.patch("tbhbdev.guard.state.send_refusal", autospec=True, side_effect=stub)
    assert run(bash("git commit -s -m x"))[0] == 2
    assert sent == [("agent-commit-trailer", "Bash", "state-guard")]
