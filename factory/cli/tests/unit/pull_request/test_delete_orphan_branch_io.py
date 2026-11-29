# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:ignore Ftopic

"""Tests for deleting an origin branch that has no pull request."""

import json
from typing import cast

import pytest
from unit.pull_request import pr_test_support
from unit.pull_request.pr_test_support import (
    BRANCH_LOOKUP,
    World,
    branch_cases,
    run_main,
)

host_names = pr_test_support.host_names
world = pr_test_support.world

SHA = "a" * 40
PR_LIST = "pr list --repo github.com/tbhb-dev/example --head agent/topic"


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
    return any(
        "DELETE" in cast("list[str]", call["argv"]) for call in world.calls("gh")
    )


def test_delete_orphan_branch_requires_a_branch_and_an_expected_head() -> None:
    for argv in (["delete-orphan-branch"], ["delete-orphan-branch", "topic"]):
        with pytest.raises(SystemExit) as exc:
            run_main(*argv)
        assert exc.value.code == 2


@pytest.mark.parametrize("prs", [[], [{"number": 4, "state": "CLOSED"}]])
def test_delete_orphan_branch_deletes_a_branch_with_no_live_pr(
    world: World, prs: list[dict[str, object]]
) -> None:
    world.fake("gh", cases=orphan_cases(prs), stdout="deleted\n")
    assert run_delete() == 0
    argvs = [call["argv"] for call in world.calls("gh.repo") + world.calls("gh")]
    assert argvs[-1] == [
        *["api", "--hostname", "github.com", "--method", "DELETE"],
        "repos/tbhb-dev/example/git/refs/heads/agent%2Ftopic",
    ]
    assert len(argvs) == 4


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


@pytest.mark.parametrize("head", ["b" * 40, None, ""])
def test_delete_orphan_branch_refuses_a_head_that_differs(
    world: World, head: object
) -> None:
    world.fake("gh", cases=orphan_cases(head=head))
    with pytest.raises(
        SystemExit, match=r"^branch agent/topic is not at the expected commit$"
    ):
        run_delete()
    assert not deleted(world)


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
