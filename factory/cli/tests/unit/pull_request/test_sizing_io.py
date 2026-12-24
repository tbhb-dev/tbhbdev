# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for pull request sizing."""

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
lazy import subprocess

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request import size_gate
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.testing.builders.pr_draft_samples import BASE, GEN, OTHER
from tbhbdev.testing.fixtures import pr_test_support
from tbhbdev.testing.fixtures.pr_test_support import (
    REAL_GIT,
    REAL_RUN,
    REAL_SCC,
    REAL_SIZE_COUNTS,
    REAL_TARGET_IS_ORIGIN,
    World,
    as_mock,
    assert_trunk_count,
    branch_cases,
    gh_argvs,
    remote_default,
    run_main,
    write_draft,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

host_names = pr_test_support.host_names
world = pr_test_support.world


@pytest.mark.parametrize(
    ("base", "merged_parent"),
    [
        ("parent", None),
        ("parent", "parent"),
        ("parent", "fetched/heads/parent"),
        ("main", None),
    ],
)
def test_size_counts_only_the_drafts_own_lines(
    world: World,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    base: str,
    merged_parent: str | None,
) -> None:
    assert REAL_SCC is not None
    (world.bin / "scc").unlink()
    path = (os.environ["PATH"], str(Path(REAL_SCC).absolute().parent), os.defpath)
    mocker.patch.dict(os.environ, {"PATH": os.pathsep.join(path)})
    as_mock(pr_tools.git).side_effect = REAL_GIT
    as_mock(pr_tools.run).side_effect = REAL_RUN
    as_mock(size_gate.size_counts).side_effect = REAL_SIZE_COUNTS

    world.git("switch", "-qc", "parent")
    (world.root / "parent.py").write_text("parent = 1\n")
    world.git("add", "parent.py")
    world.commit("parent work")
    world.git("switch", "-q", "main")
    for name in ("first", "second"):
        (world.root / f"{name}.py").write_text(f"{name} = 1\n")
        world.git("add", f"{name}.py")
        world.commit(f"{name} main change")
    remote_default(world, world.root.parent, "main")
    remote = world.git("remote", "get-url", "origin")
    world.git("push", "-q", remote, f"parent:refs/heads/{merged_parent or 'parent'}")

    world.git("switch", "-qc", "child")
    if merged_parent is not None:
        world.git("merge", "-q", "--no-edit", "parent")
    (world.root / "child.py").write_text("child = 1\n")
    world.git("add", "child.py")
    world.commit("child work")
    write_draft(world, f"---\nbase: {base}\n---\n" + BASE)
    assert run_main("check") == 0
    assert capsys.readouterr() == (
        "1 code lines, limit 400\n1 raw lines, limit 1500\nOK: the draft conforms\n",
        "",
    )


def test_check_counts_an_explicit_base_with_gh_repo(
    world: World,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    remote_default(world, tmp_path, "trunk")
    monkeypatch.setenv("GH_REPO", "tbhb-dev/example")
    as_mock(pr_tools.git).side_effect = REAL_GIT
    as_mock(pr_tools.run).side_effect = REAL_RUN
    counter = as_mock(size_gate.size_counts)
    counter.return_value = size_gate.SizeCounts(401, 400, 401, 1500, "code")
    write_draft(world, "---\nbase: trunk\n---\n" + BASE)

    assert run_main("check") == 1
    assert_trunk_count(counter, world)


@pytest.mark.parametrize("local_mirror", [False, True], ids=["github", "local-mirror"])
def test_create_counts_against_origin_fetch_repository(
    world: World,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    local_mirror: bool,
) -> None:
    push_repo = "example-org/fork"
    if local_mirror:
        remote_default(world, tmp_path, "main")
        push_repo = "tbhb-dev/example"
    push_url = f"https://github.com/{push_repo}.git"
    world.git("config", "remote.origin.pushurl", push_url)
    monkeypatch.delenv("GH_REPO", raising=False)
    as_mock(pr_repository.target_is_origin).side_effect = REAL_TARGET_IS_ORIGIN
    counter = as_mock(size_gate.size_counts)
    world.fake(
        "gh",
        cases={
            f"repo view {push_url}": {
                "rc": 0,
                "stdout": json.dumps(
                    {
                        "nameWithOwner": push_repo,
                        "url": f"https://github.com/{push_repo}",
                    }
                ),
                "stderr": "",
            },
            "repo view /": {"rc": 1, "stdout": "", "stderr": "invalid repository"},
            **branch_cases(),
        },
    )
    write_draft(world)

    assert run_main("create", "--dry-run") == 0
    counter.assert_called_once()
    assert counter.call_args.args == ("refs/remotes/origin/main", "HEAD")
    assert not any("nameWithOwner,url" in argv for argv in gh_argvs(world))


GITHUB = "https://github.com/tbhb-dev/example.git"


def serve_github(path: Path) -> None:
    """Answer Git's calls to the GitHub URL from the repository at PATH."""

    def local(argv: Sequence[str]) -> list[str]:
        return [str(path) if arg == GITHUB else arg for arg in argv]

    def git(*argv: str, cwd: Path | None = None) -> tuple[int, str]:
        return REAL_GIT(*local(argv), cwd=cwd)

    def run(
        argv: Sequence[str], *, cwd: Path | None = None, stdin: str = ""
    ) -> subprocess.CompletedProcess[str]:
        return REAL_RUN(local(argv), cwd=cwd, stdin=stdin)

    as_mock(pr_tools.git).side_effect = git
    as_mock(pr_tools.run).side_effect = run


class Mains(NamedTuple):
    """Which main each copy has, and the subject of the branch's merge of it."""

    origin: str
    github: str | None
    tracking: str
    subject: str
    after: str


@pytest.mark.parametrize(
    "case",
    [
        # The run fetched main from GitHub and merged it; origin is older.
        Mains("old", "new", "new", "chore: merge main", "new"),
        # Only GitHub knows the merged commit as main.
        Mains("old", "new", "old", "chore: catch up", "new"),
        # Without a network, the tracking ref stays and is enough.
        Mains("old", None, "new", "chore: catch up", "new"),
        # Without a network, the merge on the branch is enough.
        Mains("old", None, "old", "chore: merge main", "old"),
        # origin is ahead of the tracking ref.
        Mains("new", None, "old", "chore: catch up", "new"),
    ],
    ids=["origin-behind", "github-ahead", "offline", "offline-merge", "origin-ahead"],
)
def test_create_credits_only_the_branchs_own_commits(
    world: World, tmp_path: Path, case: Mains
) -> None:
    mains = {"old": world.git("rev-parse", "HEAD")}
    world.git("switch", "-q", "-c", "topic")
    world.commit(f"mine\n\nGenerated-by: {GEN}")
    world.git("switch", "-q", "main")
    world.commit(f"landed\n\nGenerated-by: {OTHER}")
    mains["new"] = world.git("rev-parse", "HEAD")
    remote_default(world, tmp_path, "main")
    mirror = tmp_path / "remote.git"
    world.git("push", "-q", "-f", str(mirror), f"{mains[case.origin]}:refs/heads/main")
    served = tmp_path / "github.git"
    if case.github is not None:
        world.git("init", "-q", "--bare", "-b", "main", str(served))
        world.git("push", "-q", str(served), f"{mains[case.github]}:refs/heads/main")
    world.git("config", "remote.origin.pushurl", GITHUB)
    world.git("switch", "-q", "topic")
    world.git("merge", "-q", "--no-ff", "-m", case.subject, "main")
    world.git("branch", "-f", "main", mains["old"])
    world.git("update-ref", "refs/remotes/origin/main", mains[case.tracking])
    serve_github(served)
    write_draft(world)

    assert run_main("create") == 0

    assert world.git("rev-parse", "refs/remotes/origin/main") == mains[case.after]
    body = str(world.calls("gh")[-1]["stdin"])
    assert body.endswith(f"\n\nv\n\nGenerated-by: {GEN};part=build\n")
