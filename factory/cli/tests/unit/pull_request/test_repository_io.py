# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for pull request repository."""

from typing import TYPE_CHECKING

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.pull_request import attribution as pr_attribution
from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request import size_gate
from tbhbdev.testing.builders.pr_draft_samples import BASE
from tbhbdev.testing.fixtures import pr_test_support
from tbhbdev.testing.fixtures.pr_test_support import (
    TARGET,
    VISIBILITY_READ,
    World,
    as_mock,
    assert_trunk_count,
    base_case,
    branch_cases,
    edit_cases,
    gh_argvs,
    remote_default,
    run_main,
    write_draft,
)

if TYPE_CHECKING:
    from pathlib import Path


host_names = pr_test_support.host_names
world = pr_test_support.world


def test_a_draft_without_a_base_takes_the_default_branch(
    world: World, tmp_path: Path, mocker: MockerFixture
) -> None:
    counted = as_mock(size_gate.size_counts)
    mocker.patch.object(
        pr_attribution, "branch_trailers", autospec=True, return_value=[]
    )
    world.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
    world.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    remote_default(world, tmp_path, "trunk")
    write_draft(world, BASE)
    run_main("check")
    assert_trunk_count(counted, world)


def test_the_default_branch_ignores_a_tag_of_the_same_name(
    world: World, tmp_path: Path, mocker: MockerFixture
) -> None:
    mocker.patch.object(
        pr_attribution, "branch_trailers", autospec=True, return_value=[]
    )
    world.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
    world.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    world.git("tag", "origin/trunk")
    remote_default(world, tmp_path, "trunk")
    assert pr_repository.default_base() == "trunk"


def test_the_remote_default_beats_a_stale_origin_head(
    world: World, tmp_path: Path
) -> None:
    world.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
    world.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    remote_default(world, tmp_path, "main")
    assert pr_repository.default_base() == "main"


def test_an_unreachable_remote_falls_back_to_origin_head(
    world: World, tmp_path: Path
) -> None:
    world.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
    world.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    world.git("remote", "set-url", "origin", str(tmp_path / "missing.git"))
    assert pr_repository.default_base() == "trunk"


def test_gh_repo_refuses_a_guessed_default_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GH_REPO", "other/repo")
    with pytest.raises(SystemExit, match="default branch of GH_REPO"):
        pr_repository.default_base()


def unset_origin_head(world: World, url: str) -> None:
    world.git("symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    world.git("remote", "set-url", "origin", url)


def test_an_unset_origin_head_reads_the_remotes_own_default(
    world: World, tmp_path: Path
) -> None:
    remote = tmp_path / "remote.git"
    world.git("init", "-q", "--bare", "-b", "dev", str(remote))
    world.git("push", "-q", str(remote), "HEAD:refs/heads/dev")
    unset_origin_head(world, str(remote))
    assert pr_repository.default_base() == "dev"


def test_create_reads_the_default_branch_once(
    world: World, mocker: MockerFixture
) -> None:
    answers = iter(["trunk", "dev", "other"])
    read = mocker.patch.object(
        pr_repository, "default_base", autospec=True, side_effect=lambda: next(answers)
    )
    counted = as_mock(size_gate.size_counts)
    trailers = mocker.patch.object(
        pr_attribution, "branch_trailers", autospec=True, return_value=[]
    )
    world.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
    write_draft(world)
    assert run_main("create") == 0
    assert read.call_count == 1
    assert counted.call_args.args[0] == "refs/remotes/origin/trunk"
    trailers.assert_called_once_with("trunk")
    _, call = world.calls("gh")
    argv = call["argv"]
    assert isinstance(argv, list)
    assert argv[-2:] == ["--base", "trunk"]


@pytest.mark.parametrize("kind", ["unreachable", "empty"])
def test_an_unreadable_remote_default_refuses_without_a_guess(
    world: World, tmp_path: Path, kind: str
) -> None:
    remote = tmp_path / "remote.git"
    if kind == "empty":
        world.git("init", "-q", "--bare", "-b", "dev", str(remote))
    unset_origin_head(world, str(remote))
    with pytest.raises(SystemExit, match="cannot find the default branch"):
        pr_repository.default_base()


@pytest.mark.parametrize(
    ("stdout", "rc", "want"),
    [("PRIVATE\n", 0, "PRIVATE"), ("", 0, ""), ("PRIVATE\n", 1, ""), ("", 1, "")],
)
def test_the_visibility_read_names_the_target_and_is_empty_when_it_fails(
    world: World, stdout: str, rc: int, want: str
) -> None:
    world.fake("gh", cases=edit_cases(None, stdout, rc))
    assert pr_repository.repo_visibility(TARGET) == want
    (read,) = world.calls("gh.repo")
    assert read["argv"] == ["repo", "view", TARGET, *VISIBILITY_READ]


@pytest.mark.parametrize(
    "target",
    ["tbhb-dev/tbhbdev", "A1-b/.github", "o/a.b_c-d", "o/..a", "o/x", "9/9"],
)
def test_a_well_formed_target_is_read(world: World, target: str) -> None:
    answer: dict[str, object] = {"rc": 0, "stdout": "PRIVATE\n", "stderr": ""}
    world.fake("gh", cases={"repo view": answer})
    assert pr_repository.repo_visibility(target) == "PRIVATE"
    (read,) = world.calls("gh.repo")
    assert read["argv"] == ["repo", "view", target, *VISIBILITY_READ]


@pytest.mark.parametrize(
    "target",
    [
        "",
        "tools",
        "o/",
        "/x",
        "o/n/extra",
        "-o/x",
        "o/.",
        "o/..",
        "o/x y",
        "o/x\n",
        "\no/x",
        "o/é",
        "é/x",
        "o x/y",
        "o/x;y",
    ],
)
def test_a_malformed_target_is_empty_without_a_gh_call(
    world: World, target: str
) -> None:
    answer: dict[str, object] = {"rc": 0, "stdout": "PRIVATE\n", "stderr": ""}
    world.fake("gh", cases={"repo view": answer})
    assert pr_repository.repo_visibility(target) == ""
    assert world.calls("gh.repo") == []


@pytest.mark.parametrize(
    ("answer", "want"),
    [
        (base_case(TARGET, "PRIVATE"), "PRIVATE"),
        (base_case(TARGET, "PUBLIC"), "PUBLIC"),
        (base_case(TARGET, ""), ""),
        (base_case(TARGET, None), ""),
        (base_case(TARGET, "PRIVATE", rc=1), ""),
        (base_case("", "PRIVATE"), ""),
        (base_case(None, "PRIVATE"), ""),
        (base_case(7, "PRIVATE"), ""),
        (base_case("a/b/c", "PRIVATE"), ""),
        (base_case("not a name", "PRIVATE"), ""),
        (base_case("o/..", "PRIVATE"), ""),
        ({"rc": 0, "stdout": "[]", "stderr": ""}, ""),
        ({"rc": 0, "stdout": "PRIVATE\n", "stderr": ""}, ""),
        ({"rc": 0, "stdout": '{"visibility": "PRIVATE"}', "stderr": ""}, ""),
        ({"rc": 0, "stdout": '{"nameWithOwner": "o/n"}', "stderr": ""}, ""),
    ],
)
def test_the_base_visibility_counts_only_with_a_parsed_name(
    world: World, answer: dict[str, object], want: str
) -> None:
    world.fake("gh", cases={"repo view": answer})
    assert pr_repository.base_visibility() == want
    (read,) = world.calls("gh.repo")
    assert read["argv"] == ["repo", "view", "--json", "nameWithOwner,visibility"]


@pytest.mark.parametrize(
    "url",
    [
        "git@github.com:tbhb-dev/example.git",
        "git@github.com:tbhb-dev/example",
        "https://github.com/tbhb-dev/example.git",
        "https://github.com/tbhb-dev/example",
        "https://github.com/tbhb-dev/example/",
        "https://user@github.com/tbhb-dev/example.git",
        "ssh://git@github.com/tbhb-dev/example.git",
        "ssh://git@ssh.github.com:443/tbhb-dev/example.git",
        "HTTPS://GitHub.com/tbhb-dev/example.git",
    ],
)
def test_a_github_origin_names_its_repository_without_a_gh_call(
    world: World, url: str
) -> None:
    world.git("remote", "set-url", "origin", url)
    world.fake("gh", cases={"repo view": {"rc": 1, "stdout": "", "stderr": "refused"}})
    assert pr_repository.origin_repository() == "tbhb-dev/example"
    assert gh_argvs(world) == []


def test_a_failed_origin_read_prints_gh_stderr(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.git("remote", "set-url", "origin", "https://example.test/o/n.git")
    world.fake(
        "gh", cases={"repo view": {"rc": 1, "stdout": "", "stderr": "budget spent\n"}}
    )
    with pytest.raises(SystemExit, match="cannot resolve origin's GitHub repository"):
        pr_repository.origin_repository()
    assert "budget spent" in capsys.readouterr().err
    assert len(gh_argvs(world)) == 1


def test_a_non_github_origin_reads_the_repository_through_gh(world: World) -> None:
    url = "https://example.test/o/n.git"
    world.git("remote", "set-url", "origin", url)
    world.fake("gh", cases=branch_cases())
    assert pr_repository.origin_repository() == "tbhb-dev/example"
    assert gh_argvs(world) == [["repo", "view", url, "--json", "nameWithOwner,url"]]
