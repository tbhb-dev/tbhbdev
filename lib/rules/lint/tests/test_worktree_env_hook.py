# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).absolute().parents[2]
BASELINE = ROOT / "repo/baseline"
SOURCE = BASELINE / "files/.github/worktree-env-hook.sh"
SHIM = ".bazel_env/bin/gitleaks"
CONFIG = ".gitleaks.toml"
LABEL = "//:bazel_env"
CHECKSUM = "sha256sum" if shutil.which("sha256sum") else "shasum -a 256"
REMEDY = (
    f"bazelisk run {LABEL} -- update-symlink && test -e {SHIM} "
    f'&& {CHECKSUM} < {CONFIG} > "$(git rev-parse --git-path worktree-env-ok)"'
)
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "PATH": os.environ["PATH"],
}
CONFIGS = sorted((BASELINE / "seed").glob("*/pre-commit-config.yaml"))


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, env=GIT_ENV, check=True, capture_output=True
    )


def _run(cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SOURCE), SHIM, CONFIG, LABEL],
        cwd=cwd,
        env=GIT_ENV,
        capture_output=True,
        text=True,
        check=False,
    )


def _install_shim(checkout: Path, *, mtime: int) -> Path:
    shim = checkout / SHIM
    shim.parent.mkdir(parents=True, exist_ok=True)
    shim.write_text("#!/bin/sh\n")
    shim.chmod(0o755)
    os.utime(shim, (mtime, mtime))
    return shim


@pytest.fixture
def main_checkout(tmp_path: Path) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / CONFIG).write_text("title = 'x'\n")
    os.utime(main / CONFIG, (2000, 2000))
    _git(main, "add", CONFIG)
    _git(main, "commit", "-q", "-m", "init")
    return main


@pytest.fixture
def worktree(main_checkout: Path, tmp_path: Path) -> Path:
    tree = tmp_path / "tree"
    _git(main_checkout, "worktree", "add", "-q", str(tree), "-b", "work")
    os.utime(tree / CONFIG, (2000, 2000))
    return tree


def test_fresh_worktree_shim_passes(worktree: Path) -> None:
    _install_shim(worktree, mtime=3000)
    result = _run(worktree)
    assert result.returncode == 0, result
    assert not result.stderr


def test_missing_worktree_shim_fails(worktree: Path, main_checkout: Path) -> None:
    _install_shim(main_checkout, mtime=3000)
    result = _run(worktree)
    assert result.returncode == 1, result
    assert f"{SHIM} is missing in this worktree" in result.stderr
    assert REMEDY in result.stderr.splitlines()


def test_stale_worktree_shim_fails(worktree: Path) -> None:
    _install_shim(worktree, mtime=1000)
    result = _run(worktree)
    assert result.returncode == 1, result
    assert f"{SHIM} is older than {CONFIG}" in result.stderr
    assert REMEDY in result.stderr.splitlines()


def test_cached_worktree_shim_passes_after_remedy(worktree: Path) -> None:
    # Bazel exposes the generated script through a symlink to its output tree.
    output = worktree.parent / "output"
    shim = _install_shim(output, mtime=1000)
    (worktree / SHIM).parent.parent.symlink_to(output / ".bazel_env")
    shim.chmod(0o555)
    before = shim.stat().st_mtime_ns

    bazelisk = worktree.parent / "bazelisk"
    bazelisk.write_text(f'#!/bin/sh\n[ "$*" = "run {LABEL} -- update-symlink" ]\n')
    bazelisk.chmod(0o755)
    failure = _run(worktree)
    assert failure.returncode == 1, failure
    subprocess.run(
        ["bash", "-c", failure.stderr.splitlines()[-1]],
        cwd=worktree,
        env=GIT_ENV | {"PATH": f"{bazelisk.parent}{os.pathsep}{GIT_ENV['PATH']}"},
        check=True,
    )
    assert shim.stat().st_mtime_ns == before
    result = _run(worktree)
    assert result.returncode == 0, result

    (worktree / CONFIG).write_text("title = 'changed'\n")
    assert _run(worktree).returncode == 1

    (worktree / CONFIG).write_text("title = 'x'\n")
    shim.unlink()
    result = _run(worktree)
    assert result.returncode == 1, result
    assert f"{SHIM} is missing in this worktree" in result.stderr


def test_main_checkout_is_not_checked(main_checkout: Path) -> None:
    result = _run(main_checkout)
    assert result.returncode == 0, result
    assert not result.stderr


@pytest.mark.parametrize("config", CONFIGS, ids=[p.parent.name for p in CONFIGS])
def test_hook_is_wired(config: Path) -> None:
    manifest = tomllib.loads((BASELINE / "manifest.toml").read_text())
    (entry,) = (
        entry
        for entry in manifest["file"]
        if entry["source"] == "files/.github/worktree-env-hook.sh"
    )
    assert entry["path"] == ".github/worktree-env-hook.sh"
    assert entry["mode"] == "bytes"
    assert entry["visibility"] == "all"
    hooks = {
        hook["id"]: hook
        for repo in yaml.safe_load(config.read_text())["repos"]
        for hook in repo["hooks"]
    }
    hook = hooks["bazel-env"]
    assert hook["always_run"]
    assert hook["pass_filenames"] is False
    assert hook["entry"] == f"bash .github/worktree-env-hook.sh {SHIM} {CONFIG} {LABEL}"
