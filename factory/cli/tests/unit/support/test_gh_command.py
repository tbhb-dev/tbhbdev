# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for captured, non-interactive gh calls."""

import subprocess
from unittest.mock import Mock

import pytest

from tbhbdev.support import gh_command


@pytest.mark.parametrize("inherit", [True, False])
def test_run_uses_the_selected_environment(
    monkeypatch: pytest.MonkeyPatch, inherit: bool
) -> None:
    monkeypatch.setenv("GH_CONFIG_DIR", "inherited")
    monkeypatch.setenv("GH_PROMPT_DISABLED", "0")
    env = None if inherit else {"GH_CONFIG_DIR": "selected"}
    argv = ["gh", "api", "example"]
    reply = subprocess.CompletedProcess(argv, 0, "reply", "")
    invoke = Mock(return_value=reply)
    monkeypatch.setattr(subprocess, "run", invoke)

    assert gh_command.run(argv, env=env, stdin="request") is reply
    assert invoke.call_args.args == (argv,)
    options = invoke.call_args.kwargs
    assert options["input"] == "request"
    assert options["text"] is True
    assert options["env"]["GH_CONFIG_DIR"] == ("inherited" if inherit else "selected")
    assert options["env"]["GH_PROMPT_DISABLED"] == "1"
    assert env == (None if inherit else {"GH_CONFIG_DIR": "selected"})


def test_run_raises_one_error_with_the_exit_code_and_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    argv = ["/example/bin/gh", "pr", "view", "1"]
    reply = subprocess.CompletedProcess(argv, 4, b"reply\n", b"denied\n")
    invoke = Mock(return_value=reply)
    monkeypatch.setattr(subprocess, "run", invoke)

    with pytest.raises(gh_command.GhCommandError, match="exit 4") as error:
        gh_command.run(argv, stdin=b"")

    assert invoke.call_args.args == (argv,)
    assert invoke.call_args.kwargs["text"] is False
    assert error.value.returncode == 4
    assert error.value.stdout == b"reply\n"
    assert error.value.stderr == b"denied\n"
