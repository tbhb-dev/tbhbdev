# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:ignore Ftopic

"""Tests for deleting an origin branch that has no pull request."""

import json
from typing import TYPE_CHECKING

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
    from subprocess import CompletedProcess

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
    return any("DELETE" in argv for argv in gh_argvs(world))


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
    assert gh_argvs(world) == [
        ["repo", "view", ORIGIN, "--json", "nameWithOwner,url"],
        BRANCH_LOOKUP.split(),
        [*PR_LIST.split(), "--state", "all", "--json", "number,state"],
        BRANCH_LOOKUP.split(),
        [
            "api",
            "--hostname",
            "github.com",
            "--method",
            "DELETE",
            "repos/tbhb-dev/example/git/refs/heads/agent%2Ftopic",
        ],
    ]


def test_delete_orphan_branch_uses_origin_push_url_for_a_mirror(world: World) -> None:
    world.git("remote", "set-url", "origin", str(world.root.parent / "mirror.git"))
    world.git("config", "remote.origin.pushurl", ORIGIN)
    cases = orphan_cases()
    cases[f"repo view {ORIGIN}"] = cases.pop("repo view")
    cases["api --hostname github.com --method DELETE"] = {
        "rc": 0,
        "stdout": "",
        "stderr": "",
    }
    world.fake("gh", cases=cases, rc=1)

    assert run_delete() == 0
    assert gh_argvs(world)[0] == ["repo", "view", ORIGIN, "--json", "nameWithOwner,url"]
    assert deleted(world)


@pytest.mark.parametrize("head", ["b" * 40, None])
def test_delete_orphan_branch_refuses_when_the_final_read_cannot_confirm_the_tip(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    head: object,
) -> None:
    world.fake("gh", cases=orphan_cases(), stdout="deleted\n")
    run = pr_tools.run

    def change_after_listing(
        argv: Sequence[str], *, cwd: Path | None = None, stdin: str = ""
    ) -> CompletedProcess[str]:
        done = run(argv, cwd=cwd, stdin=stdin)
        if list(argv[1:3]) == ["pr", "list"]:
            cases = orphan_cases(head=head)
            if head is None:
                cases[BRANCH_LOOKUP] = {"rc": 1, "stdout": "", "stderr": "unreadable"}
            world.fake("gh", cases=cases, stdout="deleted\n")
        return done

    monkeypatch.setattr(pr_tools, "run", change_after_listing)
    with pytest.raises(
        SystemExit, match=r"^branch agent/topic is not at the expected commit$"
    ):
        run_delete()
    assert not deleted(world)
    assert capsys.readouterr().out == ""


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
