# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:ignore Ftopic

"""Tests for deleting an origin branch that has no pull request."""

import json
from subprocess import CompletedProcess
from typing import TYPE_CHECKING, cast

import pytest
from fake_tool import PR_ORIGIN as ORIGIN
from unit.pull_request import pr_test_support
from unit.pull_request.pr_test_support import (
    BRANCH_LOOKUP,
    World,
    branch_cases,
    gh_argvs,
    run_main,
)

from tbhbdev.pull_request import tools as pr_tools

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from pytest_mock import MockerFixture, MockType

host_names = pr_test_support.host_names
world = pr_test_support.world

SHA = "a" * 40
BRANCH_REF = "refs/heads/agent/topic"
PR_LIST = "pr list --repo github.com/tbhb-dev/example --head agent/topic"


def push_stub(*_args: str) -> CompletedProcess[str]:
    """Stand in for the arguments of ``git push``."""
    raise NotImplementedError


@pytest.fixture(autouse=True)
def git_push(mocker: MockerFixture) -> MockType:
    push = mocker.create_autospec(
        push_stub, return_value=CompletedProcess([], 0, "", "")
    )
    run = pr_tools.run

    def run_offline(
        argv: Sequence[str], *, cwd: Path | None = None, stdin: str = ""
    ) -> CompletedProcess[str]:
        if list(argv[:2]) == [pr_tools.git_executable(), "push"]:
            return cast("CompletedProcess[str]", push(*argv[1:]))
        return run(argv, cwd=cwd, stdin=stdin)

    mocker.patch.object(pr_tools, "run", autospec=True, side_effect=run_offline)
    return push


def orphan_cases(
    prs: list[dict[str, object]] | None = None,
    *,
    head: object = SHA,
    protected: object = False,
) -> dict[str, dict[str, object]]:
    cases = branch_cases()
    del cases["pr view"]
    cases[BRANCH_LOOKUP]["stdout"] = json.dumps(
        {"name": "agent/topic", "protected": protected, "commit": {"sha": head}}
    )
    cases[PR_LIST] = pr_test_support.gh_list(prs or [])
    return cases


def run_delete(branch: str = "agent/topic", sha: str = SHA) -> int:
    return run_main("delete-orphan-branch", branch, "--expect", sha)


def deleted(world: World) -> bool:
    return any("DELETE" in argv for argv in gh_argvs(world))


def test_delete_orphan_branch_requires_a_branch_and_an_expected_head() -> None:
    for argv in (["delete-orphan-branch"], ["delete-orphan-branch", "topic"]):
        with pytest.raises(SystemExit) as exc:
            run_main(*argv)
        assert exc.value.code == 2


@pytest.mark.parametrize("prs", [[], [{"number": 4, "state": "CLOSED"}]])
def test_delete_orphan_branch_deletes_a_branch_with_no_live_pr(
    world: World, git_push: MockType, prs: list[dict[str, object]]
) -> None:
    world.fake("gh", cases=orphan_cases(prs), stdout="deleted\n")
    assert run_delete() == 0
    assert gh_argvs(world) == [
        ["repo", "view", ORIGIN, "--json", "nameWithOwner,url"],
        BRANCH_LOOKUP.split(),
        [*PR_LIST.split(), "--state", "all", "--json", "number,state"],
    ]
    git_push.assert_called_once_with(
        "push", f"--force-with-lease={BRANCH_REF}:{SHA}", "origin", f":{BRANCH_REF}"
    )


def test_delete_orphan_branch_uses_origin_push_url_for_a_mirror(
    world: World, git_push: MockType
) -> None:
    world.git("remote", "set-url", "origin", str(world.root.parent / "mirror.git"))
    world.git("config", "remote.origin.pushurl", ORIGIN)
    cases = orphan_cases()
    cases[f"repo view {ORIGIN}"] = cases.pop("repo view")
    world.fake("gh", cases=cases, rc=1)

    assert run_delete() == 0
    assert gh_argvs(world)[0] == ["repo", "view", ORIGIN, "--json", "nameWithOwner,url"]
    git_push.assert_called_once()
    assert not deleted(world)


@pytest.mark.parametrize(
    "error",
    [
        "! [rejected] agent/topic (stale info)",
        "error: the lease did not match",
        f"remote: cannot lock ref '{BRANCH_REF}': is at {'b' * 40} but expected {SHA}",
    ],
)
def test_delete_orphan_branch_reports_when_the_lease_fails(
    world: World,
    git_push: MockType,
    capsys: pytest.CaptureFixture[str],
    error: str,
) -> None:
    world.fake("gh", cases=orphan_cases(), stdout="deleted\n")
    git_push.return_value = CompletedProcess([], 1, "", error)
    with pytest.raises(
        SystemExit, match=r"^branch agent/topic moved\. Nothing was deleted\.$"
    ):
        run_delete()
    git_push.assert_called_once()
    assert not deleted(world)
    assert capsys.readouterr().out == ""


def test_delete_orphan_branch_keeps_other_push_errors(
    world: World, git_push: MockType, capsys: pytest.CaptureFixture[str]
) -> None:
    world.fake("gh", cases=orphan_cases(), stdout="deleted\n")
    error = "refs/heads/feature/lease: deletion refused by the pre-push guard\n"
    git_push.return_value = CompletedProcess([], 1, "", error)

    assert run_delete() == 1
    assert capsys.readouterr().err == error
    assert not deleted(world)


@pytest.mark.parametrize("expected", [SHA[:7], "g" * 40])
def test_delete_orphan_branch_refuses_an_invalid_expectation(
    world: World, git_push: MockType, expected: str
) -> None:
    world.fake("gh", cases=orphan_cases())
    with pytest.raises(
        SystemExit, match=r"^--expect must be a 40-digit hexadecimal SHA$"
    ):
        run_delete(sha=expected)
    assert gh_argvs(world) == []
    git_push.assert_not_called()


@pytest.mark.parametrize("state", ["OPEN", "MERGED"])
def test_delete_orphan_branch_refuses_a_branch_with_an_open_or_merged_pr(
    world: World, state: str
) -> None:
    world.fake("gh", cases=orphan_cases([{"number": 4, "state": state}]))
    with pytest.raises(SystemExit, match=f"^branch agent/topic has {state} PR 4$"):
        run_delete()
    assert not deleted(world)


@pytest.mark.parametrize("protected", [True, None, "false"])
def test_delete_orphan_branch_refuses_a_protected_branch(
    world: World, protected: object
) -> None:
    world.fake("gh", cases=orphan_cases(protected=protected))
    with pytest.raises(
        SystemExit, match=r"^branch agent/topic is protected or unreadable$"
    ):
        run_delete()
    assert not deleted(world)


@pytest.mark.parametrize("branch", ["main", "topic/../main", "a b"])
def test_delete_orphan_branch_refuses_unsafe_names(world: World, branch: str) -> None:
    world.fake("gh", cases=orphan_cases())
    with pytest.raises(SystemExit, match=r"^refusing to delete branch "):
        run_delete(branch)
    assert world.calls("gh") == []
    assert not deleted(world)


@pytest.mark.parametrize("head", ["b" * 40, None, ""])
def test_delete_orphan_branch_refuses_a_head_that_differs(
    world: World, git_push: MockType, head: object
) -> None:
    world.fake("gh", cases=orphan_cases(head=head))
    with pytest.raises(
        SystemExit, match=r"^branch agent/topic is not at the expected commit$"
    ):
        run_delete()
    assert gh_argvs(world) == [
        ["repo", "view", ORIGIN, "--json", "nameWithOwner,url"],
        BRANCH_LOOKUP.split(),
    ]
    git_push.assert_not_called()


@pytest.mark.parametrize("output", ["not JSON", "{}"])
def test_delete_orphan_branch_refuses_an_unreadable_pr_list(
    world: World, output: str
) -> None:
    cases = orphan_cases()
    cases[PR_LIST] = {"rc": 0, "stdout": output, "stderr": ""}
    world.fake("gh", cases=cases)
    with pytest.raises(SystemExit):
        run_delete()
    assert not deleted(world)
