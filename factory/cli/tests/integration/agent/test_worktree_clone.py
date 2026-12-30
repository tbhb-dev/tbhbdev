"""Standalone clone creation and Git metadata preparation."""

import os
import subprocess
from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.agent import gh_refresh, worktree_checkout
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.agent.sandbox_policy import stubs
from tbhbdev.agent.worktree import clone as worktree_clone
from tbhbdev.agent.worktree import git as worktree_git
from tbhbdev.agent.worktree import mirror as worktree_mirror
from tbhbdev.guard import pre_push_guard
from tbhbdev.testing.builders.agent_host_example import (
    commit,
    git,
    repository,
    run_request,
)


def test_copying_clone_has_no_shared_object_inode(tmp_path: Path) -> None:
    _, clone = repository(tmp_path)
    path = worktree_checkout.create(clone, "example", run_request())
    mirror = worktree_mirror.mirror_path(tmp_path, run_request().repo)
    mirror_inodes = {
        p.stat().st_ino for p in (mirror / "objects").rglob("*") if p.is_file()
    }
    run_inodes = {
        p.stat().st_ino for p in (path / ".git" / "objects").rglob("*") if p.is_file()
    }
    assert mirror_inodes
    assert run_inodes
    assert mirror_inodes.isdisjoint(run_inodes)
    assert not (path / ".git" / "objects" / "info" / "alternates").exists()


@pytest.mark.parametrize("kind", ["directory", "file", "symlink"])
def test_clone_destination_is_exclusive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    workspace = tmp_path / "run"
    if kind == "directory":
        workspace.mkdir()
    elif kind == "file":
        workspace.touch()
    else:
        workspace.symlink_to(tmp_path / "missing", target_is_directory=True)

    def unexpected(*_args: object) -> str:
        pytest.fail("git must not touch an existing destination")

    monkeypatch.setattr(worktree_git, "run", unexpected)
    with pytest.raises(FileExistsError):
        worktree_clone.clone_run(
            tmp_path / "mirror", workspace, "example", Profile.BUILD
        )


def test_clone_directory_mode_is_private_before_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[Path, int]] = []
    original = Path.mkdir

    def mkdir(path: Path, mode: int = 0o777) -> None:
        calls.append((path, mode))
        original(path, mode=mode)

    def git_command(*_args: object) -> str:
        assert calls == [(tmp_path / "workspace", 0o700)]
        return ""

    monkeypatch.setattr(Path, "mkdir", mkdir)
    monkeypatch.setattr(worktree_git, "run", git_command)
    worktree_clone.clone_run(
        tmp_path / "mirror", tmp_path / "workspace", "example", Profile.BUILD
    )


def test_host_checkout_disables_a_planted_run_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, clone = repository(tmp_path)
    original = worktree_clone.clone_run
    marker = tmp_path / "hook-executed"

    def planted(mirror: Path, workspace: Path, url: str, profile: Profile) -> None:
        original(mirror, workspace, url, profile)
        hook = workspace / ".git" / "hooks" / "post-checkout"
        hook.parent.mkdir()
        hook.write_text(f'#!/bin/sh\nprintf invoked > "{marker}"\n')
        hook.chmod(0o700)

    monkeypatch.setattr(worktree_clone, "clone_run", planted)
    path = worktree_checkout.create(clone, "planted", run_request())
    assert (path / "tracked").read_text() == "initial\n"
    assert not marker.exists()


def test_git_shape_is_prepared_and_repeatable(tmp_path: Path) -> None:
    directory = tmp_path / ".git"
    directory.mkdir()
    worktree_clone.prepare_git(tmp_path)
    assert (directory / "config.worktree").read_text() == ""
    assert (directory / "commondir").read_text() == ".\n"
    assert (directory / "info" / "exclude").read_text() == stubs.exclude_text()
    assert list((directory / "modules").iterdir()) == []
    worktree_clone.prepare_git(tmp_path)
    assert (directory / "info" / "exclude").read_text() == stubs.exclude_text()


@pytest.mark.parametrize(
    "name", ["config.worktree", "info", "info/exclude", "modules", "commondir"]
)
@pytest.mark.parametrize("kind", ["symlink", "broken-symlink", "content", "wrong-type"])
def test_git_shape_refuses_redirected_or_unexpected_entries(
    tmp_path: Path, name: str, kind: str
) -> None:
    directory = tmp_path / ".git"
    directory.mkdir()
    entry = directory / name
    entry.parent.mkdir(parents=True, exist_ok=True)
    if "symlink" in kind:
        target = tmp_path / "target"
        if kind == "symlink":
            target.write_text("untouched")
        entry.symlink_to(target)
    elif name in {"info", "modules"} and kind == "content":
        entry.mkdir()
        (entry / "plant").touch()
    elif (name in {"info", "modules"}) == (kind == "wrong-type"):
        entry.write_text("unexpected")
    else:
        entry.mkdir()
    with pytest.raises(Invalid) as caught:
        worktree_clone.prepare_git(tmp_path)
    assert str(caught.value) == f"unexpected git metadata: {name}"


def test_git_shape_follows_checkout_and_hooks_and_supports_real_commits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, clone = repository(tmp_path)
    original_git = worktree_git.run
    original_shape = worktree_clone.prepare_git
    checked: list[str] = []

    def git_before_shape(path: Path, *args: str) -> str:
        if args[0] == "checkout":
            assert not (path / ".git/config.worktree").exists()
            assert not (path / ".git/modules").exists()
            assert not (path / ".git/commondir").exists()
            checked.append("checkout")
        return original_git(path, *args)

    def shape_after_hooks(path: Path) -> None:
        assert checked == ["checkout"]
        assert (path / "tracked").read_text() == "initial\n"
        assert (path / ".git/hooks/pre-commit").is_file()
        checked.append("shape")
        original_shape(path)

    monkeypatch.setattr(worktree_git, "run", git_before_shape)
    monkeypatch.setattr(worktree_clone, "prepare_git", shape_after_hooks)
    workspace = worktree_checkout.create(clone, "shape", run_request())
    assert checked == ["checkout", "shape"]
    before = git(workspace, "rev-parse", "HEAD")
    (workspace / "tracked").write_text("committed\n")
    assert commit(workspace, "shape fixture") != before
    assert git(workspace, "status", "--porcelain") == ""


def test_git_shape_writes_exact_paths_before_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / ".git"
    directory.mkdir()
    mkdir = Path.mkdir
    write_text = Path.write_text
    calls: list[tuple[str, str, str]] = []

    def make(path: Path) -> None:
        calls.append(("mkdir", str(path), ""))
        mkdir(path)

    def write(path: Path, text: str) -> int:
        calls.append(("write", str(path), text))
        return write_text(path, text)

    monkeypatch.setattr(Path, "mkdir", make)
    monkeypatch.setattr(Path, "write_text", write)
    worktree_clone.prepare_git(tmp_path)
    assert calls == [
        ("write", str(directory / "config.worktree"), ""),
        ("mkdir", str(directory / "info"), ""),
        ("write", str(directory / "info" / "exclude"), stubs.exclude_text()),
        ("mkdir", str(directory / "modules"), ""),
        ("write", str(directory / "commondir"), ".\n"),
    ]


def test_clone_excludes_srt_stubs_only_at_root(tmp_path: Path) -> None:
    _, clone = repository(tmp_path)
    workspace = worktree_checkout.create(clone, "stubs", run_request())
    assert (workspace / ".git" / "info" / "exclude").read_text() == stubs.exclude_text()
    (workspace / ".claude").mkdir()
    for rel in (".bashrc", ".mcp.json", ".claude/agents", ".claude/commands"):
        (workspace / rel).touch()
    assert git(workspace, "status", "--porcelain") == ""
    nested = workspace / "sub"
    nested.mkdir()
    (nested / ".bashrc").touch()
    assert git(workspace, "status", "--porcelain") == "?? sub/"


def test_build_git_uses_the_run_gh_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    worktree_git.run(mirror, "init", "--bare", "--template=")
    clone = tmp_path / "clone"
    worktree_clone.clone_run(
        mirror, clone, "https://example.test/repo.git", Profile.BUILD
    )
    helper = tmp_path / "gh"
    helper.write_text('#!/bin/sh\ncat "$GH_CONFIG_DIR/credential"\n')
    helper.chmod(0o700)
    value = "username=example\npassword=example-run-credential\n"
    (tmp_path / "credential").write_text(value)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GH_CONFIG_DIR", str(tmp_path))
    config = tmp_path / "global"
    config.write_text('[credential]\nhelper = "!echo username=x; echo password=x"\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    output = subprocess.check_output(
        ["git", "-C", str(clone), "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        text=True,
        timeout=10,
    )
    assert output.endswith(value)


def test_checkout_shows_only_the_refs_this_launch_fetched(tmp_path: Path) -> None:
    seed, clone = repository(tmp_path)
    old = commit(seed, "old tip")
    git(seed, "push", "origin", "HEAD:refs/heads/old-topic", "HEAD:refs/heads/topic")
    first = run_request(fetch_refs=["refs/heads/old-topic", "refs/heads/topic"])
    worktree_checkout.create(clone, "first", first)
    new = commit(seed, "new tip")
    git(seed, "push", "origin", "HEAD:refs/heads/topic")

    path = worktree_checkout.create(
        clone, "second", run_request(fetch_refs=["refs/heads/topic"])
    )

    assert git(path, "rev-parse", "origin/fetched/heads/topic") == new
    git(path, "fetch", "origin")
    assert git(path, "for-each-ref", "--format=%(refname)", "refs/remotes/origin") == (
        "refs/remotes/origin/HEAD\n"
        "refs/remotes/origin/fetched/heads/topic\n"
        "refs/remotes/origin/main"
    )
    mirror = worktree_mirror.mirror_path(tmp_path, first.repo)
    assert git(mirror, "rev-parse", "refs/heads/fetched/heads/old-topic") == old


@pytest.mark.parametrize("profile", ["build", "review"])
@pytest.mark.parametrize("xdg", [False, True, "alias", "parent-alias"])
def test_prelaunch_git_protocol(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    profile: str,
    xdg: bool | str,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    if not xdg:
        monkeypatch.delenv("XDG_STATE_HOME")
    if xdg == "alias":
        target = tmp_path / "state-target"
        target.mkdir()
        alias = tmp_path / "state-alias"
        alias.symlink_to(target, target_is_directory=True)
        monkeypatch.setenv("XDG_STATE_HOME", str(alias))
    if xdg == "parent-alias":
        state = tmp_path / "state"
        state.mkdir()
        target = tmp_path / "parent-target"
        target.mkdir()
        (state / "tbhbdev").symlink_to(target, target_is_directory=True)
    clone = tmp_path / "clone"
    clone.mkdir()
    (clone / ".worktrees").mkdir()
    full_sha = "c" * 40
    request = run_request(
        profile=profile, commit=full_sha if profile == "review" else None
    )
    mirror = worktree_mirror.mirror_path(tmp_path, request.repo)
    workspace = clone / ".worktrees" / "agent-protocol"
    calls: list[tuple[Path, tuple[str, ...]]] = []

    responses = {"ls-remote": "ref: refs/heads/main\tHEAD", "rev-parse": full_sha}
    responses |= {"symbolic-ref": "refs/heads/main"}
    own_branches = ["tbhbdev-review"] if profile == "review" else ["agent/protocol*"]

    def checked(path: Path, *args: str) -> str:
        # The mirror tests assert the fetch flags. This test checks when it runs.
        calls.append(
            (path, args[:1] if path == mirror and args[0] == "fetch" else args)
        )
        if args[0] == "clone":
            (workspace / ".git").mkdir()
        return responses.get(args[0], "")

    mocker.patch.object(worktree_git, "run", autospec=True, side_effect=checked)

    assert worktree_checkout.create(clone, "protocol", request) == workspace
    reference = "refs/heads/main" if profile == "build" else full_sha
    checkout = (
        ("checkout", "-b", "agent/protocol", full_sha, "--")
        if profile == "build"
        else ("checkout", "--detach", full_sha, "--")
    )
    options = ("clone", "--no-local", "--no-hardlinks", "--no-checkout", "--template=")
    helper = ("config", "--add", "credential.https://github.com.helper")
    values = ("", gh_refresh.credential_helper()) if profile == "build" else ()
    assert calls == [
        (mirror, ("init", "--bare", "--template=")),
        (mirror, (*options, str(mirror), str(workspace))),
        (
            workspace,
            (
                "config",
                "remote.origin.pushurl",
                "https://github.com/tbhb-dev/example-repo.git",
            ),
        ),
        (workspace, ("config", "core.hooksPath", str(workspace / ".git" / "hooks"))),
        *((workspace, (*helper, value)) for value in values),
        (mirror, ("ls-remote", "--symref", "--end-of-options", "origin", "HEAD")),
        (mirror, ("check-ref-format", "--branch", "main")),
        (mirror, ("fetch",)),
        (mirror, ("symbolic-ref", "HEAD", "refs/heads/main")),
        (
            mirror,
            ("rev-parse", "--verify", "--end-of-options", reference + "^{commit}"),
        ),
        (workspace, ("for-each-ref", "--format=%(refname)", "refs/remotes/origin")),
        (mirror, ("symbolic-ref", "HEAD")),
        (workspace, ("remote", "set-branches", "origin", "main", *own_branches)),
        *[(mirror, ("for-each-ref", "--format=%(refname)", "refs/heads/agent/"))]
        * (profile == "build"),
        (
            workspace,
            (
                "fetch",
                "--no-tags",
                "--no-write-fetch-head",
                "--no-recurse-submodules",
                "origin",
            ),
        ),
        (workspace, ("remote", "set-head", "origin", "--auto")),
        (workspace, checkout),
    ]
    assert workspace.is_dir()
    assert workspace.stat().st_mode & 0o777 == 0o700
    assert (workspace / ".git" / "hooks" / "pre-commit").is_file()
    assert (workspace / ".git/config.worktree").read_text() == ""
    assert (workspace / ".git/commondir").read_text() == ".\n"
    assert list((workspace / ".git/modules").iterdir()) == []
    assert (mirror / "config").read_text() == worktree_mirror.MIRROR_CONFIG.format(
        url="https://github.com/tbhb-dev/example-repo.git"
    )
    assert {p.name for p in mirror.iterdir()} == {"config", "agent-mirror.lock"}


def test_build_push_updates_its_tracking_ref_for_the_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, clone = repository(tmp_path)
    worktree_checkout.create(clone, "other", run_request())
    mirror = worktree_mirror.mirror_path(tmp_path, run_request().repo)
    for other in ("agent/push-2", "agent/push2", "agent/push-3/sub", "agent/other"):
        git(mirror, "update-ref", f"refs/heads/{other}", "refs/heads/main")
    path = worktree_checkout.create(clone, "push", run_request())
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--bare", str(remote))
    git(path, "config", "remote.origin.pushurl", str(remote))
    git(path, "fetch", "origin")
    assert git(path, "for-each-ref", "refs/remotes/origin/agent") == ""
    config = git(path, "config", "--get-all", "remote.origin.fetch")
    assert "^refs/heads/agent/push-3/sub" in config
    assert "agent/other" not in config
    first = commit(path, "first publish")
    git(
        path,
        "-c",
        "core.hooksPath=/dev/null",
        "push",
        "origin",
        "HEAD:refs/heads/agent/push",
    )
    monkeypatch.chdir(path)
    ref = "refs/heads/agent/push"
    assert pre_push_guard.fetched_tip("origin", ref, None) == first
