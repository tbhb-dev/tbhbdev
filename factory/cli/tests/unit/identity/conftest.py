# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Isolate identity tests that exercise Git, hooks and harness state."""

import json
import os
import shlex
import shutil
import sys
lazy from pathlib import Path

import pytest
import yaml

from tbhbdev.testing.builders.identity import EARLY, LAUNCH
from tbhbdev.testing.fixtures.fake_tool import pythonpath
from tbhbdev.testing.fixtures.identity import (
    AGENT_VARS,
    SRC,
    init_repo,
    install_test_hooks,
    run_git,
    stage,
)

# A prek config with only the agent-identity hook, as a tbhb-dev repository
# that stamps its docs would carry.
PREK_CONFIG = {
    "repos": [
        {
            "repo": "local",
            "hooks": [
                {
                    "id": "agent-identity-stamp-docs",
                    "name": "agent identity stamp docs",
                    "language": "system",
                    "entry": "tbhbdev identity stamp-docs",
                    "stages": ["pre-commit"],
                    "types": ["markdown"],
                    "pass_filenames": False,
                }
            ],
        }
    ]
}


@pytest.fixture(scope="session")
def fake_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A `tbhbdev` on PATH that runs this source tree, as the hooks expect."""
    path = tmp_path_factory.mktemp("bin")
    tool = path / "tbhbdev"
    tool.write_text(
        "#!/bin/sh\n"
        f"PYTHONPATH={shlex.quote(pythonpath(SRC))} "
        f'exec {shlex.quote(sys.executable)} -m tbhbdev "$@"\n',
        encoding="utf-8",
    )
    tool.chmod(0o755)
    return path


@pytest.fixture
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake_bin: Path) -> Path:
    """No injected GIT_* or agent variables, no user git config, a temp HOME."""
    # One statement, not a loop: under Bazel's clean environment there is
    # nothing to remove, and a loop body that never runs is a missed branch.
    list(map(monkeypatch.delenv, [n for n in os.environ if n.startswith(AGENT_VARS)]))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    # A hook with no cwd reads and writes the cwd's repository: keep it out of ours.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    # The agent identity, which commit-msg requires of a commit in a harness.
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "tbhb.dev Agent")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "agent@tonyburns.net")
    return tmp_path


@pytest.fixture
def repo(isolated: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = init_repo(isolated / "repo")
    monkeypatch.chdir(path)
    return path


@pytest.fixture
def plain_checkout(isolated: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A directory outside any repository, as the working directory."""
    path = isolated / "plain"
    path.mkdir()
    monkeypatch.chdir(path)
    return path


@pytest.fixture(scope="session")
def wired_seed(tmp_path_factory: pytest.TempPathFactory, fake_bin: Path) -> Path:
    """A tbhb-dev repository with `tbhbdev install`'s git hooks, built once."""
    base = tmp_path_factory.mktemp("wired-seed")
    (base / "home").mkdir()
    with pytest.MonkeyPatch.context() as patch:
        # The install writes the user's shims and harness configs, and prek its
        # cache, under HOME: they belong to the seed, not to the cases.
        patch.setenv("HOME", str(base / "home"))
        patch.setenv("XDG_CONFIG_HOME", str(base / "xdg"))
        patch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ['PATH']}")
        patch.setenv("GIT_CEILING_DIRECTORIES", str(base))
        for who in ("AUTHOR", "COMMITTER"):
            patch.setenv(f"GIT_{who}_NAME", "tbhb.dev Agent")
            patch.setenv(f"GIT_{who}_EMAIL", "agent@tonyburns.net")
        path = init_repo(base / "wired")
        (path / ".pre-commit-config.yaml").write_text(
            yaml.safe_dump(PREK_CONFIG), encoding="utf-8"
        )
        stage(path, "base.txt")
        run_git(path, "add", ".pre-commit-config.yaml")
        run_git(path, "commit", "-q", "-m", "init")
        install_test_hooks(path)
    # A case copies this tree to another path: the hooks must stay executable,
    # and nothing the install wrote may name the seed.
    hooks = [p for p in (path / ".git" / "hooks").iterdir() if p.suffix != ".sample"]
    assert hooks
    assert all(os.access(p, os.X_OK) for p in hooks), hooks
    seed = str(base).encode()
    files = [p for p in (path / ".git").rglob("*") if p.is_file()]
    named = [p for p in files if seed in p.read_bytes()]
    assert not named, named
    return path


@pytest.fixture
def wired(isolated: Path, monkeypatch: pytest.MonkeyPatch, wired_seed: Path) -> Path:
    """A copy of the seed repository, with its git hooks, in the case's directory."""
    path = isolated / "wired"
    shutil.copytree(wired_seed, path, symlinks=True)
    monkeypatch.chdir(path)
    return path


@pytest.fixture
def launch_file(repo: Path) -> Path:
    """The launch file a launcher writes before its harness starts."""
    path = repo / ".git" / "tbhbdev-state" / "launch.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"run": LAUNCH, "started_at": EARLY}))
    return path


@pytest.fixture(autouse=True)
def isolate_hook_tests(request: pytest.FixtureRequest) -> None:
    """Give I/O tests a temporary checkout and state directory."""
    if request.path.name.endswith("_io.py"):
        request.getfixturevalue("isolated")
