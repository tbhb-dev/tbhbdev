"""Real copying clones and git plants exercise the harness parent's environment."""

import dataclasses
import fnmatch
import itertools
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from tbhbdev.agent import host_tools, worktree_checkout
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.model import OS, Harness, RunPaths
from tbhbdev.agent.run_host import command_line, environment
from tbhbdev.agent.run_host.paths import planned_paths
from tbhbdev.testing.builders.agent_host_example import (
    commit,
    git,
    local_mirror_fetches,
    make_run,
    repository,
)
lazy from tbhbdev.agent.run_host.state import Run

PLANTS = ("config", "gitlink", "gitdir", "modules", "worktree", "commondir")


def plant(workspace: Path, root: Path, name: str) -> tuple[Path, Path]:
    marker, script = monitor(root)
    target = workspace
    if name in ("gitlink", "modules"):
        target = workspace / "nested"
        arguments = ["init", "--template="]
        if name == "modules":
            (workspace / ".git" / "modules").mkdir(exist_ok=True)
            arguments += [
                "--separate-git-dir",
                str(workspace / ".git" / "modules" / "x"),
            ]
        git(workspace, *arguments, str(target))
        head = commit(target, "nested fixture")
        git(workspace, "update-index", "--add", "--cacheinfo", f"160000,{head},nested")
    elif name in ("gitdir", "commondir"):
        original = workspace / ".git"
        common = root / "common.git"
        original.rename(common)
        if name == "gitdir":
            original.write_text(f"gitdir: {common}\n")
        else:
            original.mkdir()
            (original / "commondir").write_text(str(common) + "\n")
            (original / "HEAD").write_bytes((common / "HEAD").read_bytes())
            (original / "index").write_bytes((common / "index").read_bytes())
    if name == "worktree":
        git(target, "config", "extensions.worktreeConfig", "true")
        git(target, "config", "--worktree", "core.fsmonitor", str(script))
    else:
        git(target, "config", "core.fsmonitor", str(script))
    if name == "config":
        git(target, "config", "diff.external", str(script))
        (target / "tracked").write_text("modified\n")
    return marker, target


def monitor(root: Path) -> tuple[Path, Path]:
    marker = root / "git-marker"
    script = root / "monitor.sh"
    script.write_text(f"#!/bin/sh\nprintf invoked > {shlex.quote(str(marker))}\n")
    script.chmod(0o700)
    return marker, script


def parent_plant(workspace: Path, root: Path, name: str) -> tuple[Path, Path]:
    if name in PLANTS:
        return plant(workspace, root, name)
    marker, script = monitor(root)
    if name == "embedded-bare":
        target = workspace / "embedded.git"
        git(workspace, "clone", "--bare", "--template=", str(workspace), str(target))
        (target / "index").write_bytes((workspace / ".git/index").read_bytes())
        git(target, "config", "core.bare", "false")
        git(target, "config", "core.worktree", str(workspace))
        git(target, "config", "core.fsmonitor", str(script))
    elif name == "nested-config":
        nested = workspace / "nested"
        git(workspace, "init", "--template=", str(nested))
        (nested / ".gitattributes").write_text("*.txt filter=fixture\n")
        (nested / "tracked.txt").write_text("original\n")
        head = commit(nested, "nested filter fixture")
        git(workspace, "update-index", "--add", "--cacheinfo", f"160000,{head},nested")
        for key in ("core.fsmonitor", "diff.external", "filter.fixture.clean"):
            git(nested, "config", key, str(script))
        (nested / "tracked.txt").write_text("modified\n")
        target = workspace
    else:
        assert name == "worktrees-entry"
        git(workspace, "config", "extensions.worktreeConfig", "true")
        target = root / "linked"
        target.mkdir()
        entry = workspace / ".git/worktrees/planted"
        entry.mkdir(parents=True)
        (entry / "HEAD").write_bytes((workspace / ".git/HEAD").read_bytes())
        (entry / "index").write_bytes((workspace / ".git/index").read_bytes())
        (entry / "commondir").write_text("../..\n")
        (entry / "gitdir").write_text(str(target / ".git") + "\n")
        (entry / "config.worktree").write_text(f"[core]\nfsmonitor = {script}\n")
        (target / ".git").write_text(f"gitdir: {entry}\n")
        (target / "tracked").write_bytes((workspace / "tracked").read_bytes())
    return marker, target


def real_clone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: Harness
) -> tuple[Run, RunPaths]:
    monkeypatch.setenv("HOME", str(tmp_path / "operator"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    run = make_run(
        tmp_path,
        harness=harness.value,
        claude_profile="primary" if harness is Harness.CLAUDE else None,
        reason="git sandbox probe" if harness is Harness.CLAUDE else None,
    )
    run = dataclasses.replace(
        run,
        host=dataclasses.replace(
            run.host, os=OS.MACOS if sys.platform == "darwin" else OS.LINUX
        ),
    )
    parent = Path(repo.clone_path(run.home, run.request.repo)).parent
    _, clone = repository(parent)
    origin = parent / "origin"
    clone = clone.rename(parent / "example-repo")

    local_mirror_fetches(monkeypatch, origin)
    directory = tmp_path / "host-tools"
    directory.mkdir()
    prek = directory / "prek"
    prek.write_text("#!/bin/sh\nexit 0\n")
    prek.chmod(0o700)
    sandbox = dataclasses.replace(run.settings.sandbox, host_path=(str(directory),))
    run = dataclasses.replace(
        run, settings=dataclasses.replace(run.settings, sandbox=sandbox)
    )
    with host_tools.configured(run.settings, run.host.os):
        workspace = worktree_checkout.create(clone, run.files.name, run.request)
    return run, dataclasses.replace(planned_paths(run), worktree=str(workspace))


@pytest.mark.parametrize(
    "name", [*PLANTS, "embedded-bare", "nested-config", "worktrees-entry"]
)
def test_git_parent_overrides_disable_real_plants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    run, paths = real_clone(tmp_path, monkeypatch, Harness.CODEX)
    marker, target = parent_plant(Path(paths.worktree), tmp_path, name)
    control = target / "nested" if name == "nested-config" else target
    options = ("-c", "safe.bareRepository=all") if name == "embedded-bare" else ()
    positive = subprocess.run(
        ["git", *options, "status", "--porcelain"],
        cwd=control,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert positive.returncode == 0, positive.stderr
    assert marker.read_text() == "invoked"
    marker.rename(tmp_path / "positive")
    env = environment.build(
        run.settings, run.host, run.request, paths, "/usr/bin:/bin"
    ).env
    for arguments in (
        ("status", "--porcelain"),
        ("diff",),
        ("diff", "--cached"),
        ("log",),
        ("show",),
    ):
        result = subprocess.run(
            ["git", *arguments],
            cwd=target,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if name == "embedded-bare":
            assert result.returncode != 0
            if arguments[0] == "status":
                assert "safe.bareRepository" in result.stderr
        else:
            assert result.returncode == 0 or (
                result.returncode == 128
                and "cannot run :" in result.stderr
                and "external diff died" in result.stderr
            ), result.stderr
        assert not marker.exists(), arguments


def test_tool_git_environment_keeps_scratch_commits_out_of_the_run_clone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run, paths = real_clone(tmp_path, monkeypatch, Harness.CODEX)
    workspace = Path(paths.worktree)
    before = git(workspace, "rev-parse", "HEAD")
    value = environment.build(
        run.settings, run.host, run.request, paths, "/usr/bin:/bin"
    )
    command = command_line.harness(
        run.request,
        value,
        worktree=paths.worktree,
        executable="/example/codex",
        final_message="/example/output",
        stop_hooks={},
    )
    overrides = "\n".join(
        value for flag, value in itertools.pairwise(command) if flag == "-c"
    )
    shell = tomllib.loads(overrides)["shell_environment_policy"]
    inherited = value.env | {
        "GIT_DIR": str(workspace / ".git"),
        "GIT_COMMON_DIR": str(workspace / ".git"),
        "GIT_WORK_TREE": str(workspace),
        "GIT_INDEX_FILE": str(workspace / ".git/index"),
        "GIT_CONFIG_KEY_20": "core.fsmonitor",
        "GIT_CONFIG_VALUE_20": "/example/plant",
        "GIT_CONFIG_PARAMETERS": "fixture poison",
    }
    env = {
        name: value
        for name, value in inherited.items()
        if not any(fnmatch.fnmatchcase(name, pattern) for pattern in shell["exclude"])
    } | shell["set"]
    assert not [name for name in env if name.startswith("GIT_")]
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    git(scratch, "init", "--template=", ".", env=env)
    commit(scratch, "scratch", env=env)
    assert git(scratch, "log", "-1", "--format=%s") == "scratch"
    assert git(workspace, "rev-parse", "HEAD") == before
