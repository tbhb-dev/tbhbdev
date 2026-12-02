# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for pull request reopen."""

import pytest
from unit.pull_request import pr_test_support
from unit.pull_request.pr_test_support import World, run_main

host_names = pr_test_support.host_names
world = pr_test_support.world


@pytest.mark.parametrize("rc", [0, 3])
def test_reopen_reopens_the_closed_pull_request(
    world: World, capsys: pytest.CaptureFixture[str], rc: int
) -> None:
    world.fake("gh", rc=rc, stdout="out\n", stderr="err\n")
    assert run_main("reopen", "45") == rc
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("out\n", "err\n")
    calls = world.calls("gh")
    assert [call["argv"] for call in calls] == [["pr", "reopen", "45"]]
    assert all(call["stdin"] == "" for call in calls)


def test_help_lists_the_reopen_command(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        run_main("--help")
    assert "reopen" in capsys.readouterr().out
