"""Exercise pruning of the invoking account's idle Bazel output bases."""

from __future__ import annotations

import getpass
import os
import shutil
import sys
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from agent_cli_example import run_agent

from tbhbdev import userconfig
from tbhbdev.alpha.agent import bazel_servers, process_group
from tbhbdev.alpha.agent.run_host import bazel_cache

if TYPE_CHECKING:
    from pathlib import Path

OLD, YOUNG = 3 * 86400, 3600


def _age(path: Path, seconds: float = OLD) -> Path:
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))
    return path


class _Env:
    def __init__(
        self, home: Path, mp: pytest.MonkeyPatch, cap: pytest.CaptureFixture[str]
    ) -> None:
        self.home, self.mp, self.cap = home, mp, cap

    def root(self, *, darwin: bool = False) -> Path:
        self.mp.setattr(sys, "platform", "darwin" if darwin else "linux")
        rel = "Library/Caches/bazel" if darwin else ".cache/bazel"
        path = self.home / rel / f"_bazel_{getpass.getuser()}"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def base(
        self, root: Path, name: str, age: float = OLD, pid: str | None = None
    ) -> Path:
        path = root / name
        path.mkdir(parents=True, exist_ok=True)
        if pid is not None:
            (path / "server").mkdir(exist_ok=True)
            (path / "server/server.pid.txt").write_text(pid)
        return _age(path, age)

    def config(self, text: str) -> None:
        path = userconfig.path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def run(self, *args: str) -> tuple[int, list[str], str]:
        rc = run_agent(["sweep", *args])
        out, err = self.cap.readouterr()
        return rc, out.splitlines(), err


@pytest.fixture
def env(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> _Env:
    disk = SimpleNamespace(total=100, used=40, free=60)
    monkeypatch.setattr(bazel_cache, "VAR_TMP", isolated_home / "vt")
    monkeypatch.setattr(bazel_servers, "MEMORY_DISK", isolated_home / "shm")
    monkeypatch.setattr(bazel_servers, "listing", Mock(return_value=""))
    monkeypatch.setattr(shutil, "disk_usage", Mock(return_value=disk))
    return _Env(isolated_home, monkeypatch, capsys)


@pytest.mark.parametrize("darwin", [False, True])
def test_old_idle_base_removed_on_linux_and_macos(env: _Env, *, darwin: bool) -> None:
    root = env.root(darwin=darwin)
    no_pid = env.base(root, "a" * 32)
    dead_pid = env.base(root, "b" * 32, pid="999999999\n")

    rc, lines, err = env.run()

    assert (rc, err, no_pid.exists(), dead_pid.exists()) == (0, "", False, False)
    assert f"remove bazel output {no_pid} (idle)" in lines
    assert f"remove bazel output {dead_pid} (idle)" in lines


def test_live_server_and_cmdline_bases_kept(env: _Env) -> None:
    root = env.root()
    live_pid = env.base(root, "1" * 32, pid=f"{os.getpid()}\n")
    cmdline_eq = env.base(root, "2" * 32)
    cmdline_sp = env.base(root, "3" * 32)
    env.mp.setattr(process_group, "leader_start", Mock(return_value="started"))
    uid = os.getuid()
    rows = "\n".join(
        [
            f"{uid} 4001 1 1 bazel --output_base={cmdline_eq} test //...",
            f"{uid} 4002 1 1 bazel --output_base {cmdline_sp} build //...",
        ]
    )
    env.mp.setattr(bazel_servers, "listing", Mock(return_value=rows))

    rc, lines, err = env.run()

    assert (rc, err) == (0, "")
    assert (live_pid.is_dir(), cmdline_eq.is_dir(), cmdline_sp.is_dir()) == (
        True,
        True,
        True,
    )
    assert f"keep bazel output {live_pid} (server alive)" in lines
    assert f"keep bazel output {cmdline_eq} (output base in use)" in lines
    assert f"keep bazel output {cmdline_sp} (output base in use)" in lines


def test_young_base_kept(env: _Env) -> None:
    young = env.base(env.root(), "c" * 32, age=YOUNG)
    rc, lines, err = env.run()
    assert (rc, err, young.is_dir()) == (0, "", True)
    assert f"keep bazel output {young} (younger than 2d)" in lines


def test_install_cache_disk_cache_and_non_hex_names_kept(env: _Env) -> None:
    root = env.root()
    names = [
        "install",
        "cache",
        "bazel-disk-cache",
        "A" * 32,
        "a" * 31,
        "a" * 33,
        "g" * 32,
        "not-hex-at-all",
    ]
    dirs = [env.base(root, name) for name in names]
    dirs.append(env.base(root.parent, "bazel-disk-cache"))

    rc, lines, err = env.run()

    assert (rc, err) == (0, "")
    joined = "\n".join(lines)
    for directory in dirs:
        assert directory.is_dir()
        assert str(directory) not in joined


def test_unreadable_pid_files_kept(env: _Env) -> None:
    root = env.root()
    no_perm = env.base(root, "d" * 32, pid="12345\n")
    corrupt = env.base(root, "e" * 32, pid="not-a-pid\n")
    neg_pid = env.base(root, "f" * 32, pid="-1\n")
    overflow = env.base(root, "0" * 32, pid=f"{1 << 80}\n")
    locked = no_perm / "server/server.pid.txt"
    locked.chmod(0)
    try:
        rc, lines, err = env.run()
    finally:
        locked.chmod(0o600)

    assert (rc, err) == (0, "")
    for base in (no_perm, corrupt, neg_pid, overflow):
        assert base.is_dir()
        assert f"keep bazel output {base} (unreadable pid file)" in lines


def test_dry_run_lists_removed_and_kept_without_deleting(env: _Env) -> None:
    root = env.root()
    old_idle = env.base(root, "a" * 32)
    young = env.base(root, "b" * 32, age=YOUNG)

    rc, lines, err = env.run("--dry-run")

    assert (rc, err, old_idle.is_dir(), young.is_dir()) == (0, "", True, True)
    assert f"dry-run: remove bazel output {old_idle} (idle)" in lines
    assert f"dry-run: keep bazel output {young} (younger than 2d)" in lines


def test_min_age_days_config_and_errors(env: _Env) -> None:
    root = env.root()
    env.config("[agent]\nbazel_base_min_age_days = 5\n")
    three_days = env.base(root, "a" * 32, age=3 * 86400)
    six_days = env.base(root, "b" * 32, age=6 * 86400)
    rc, lines, err = env.run()
    assert (rc, err, three_days.is_dir(), six_days.exists()) == (0, "", True, False)
    assert f"keep bazel output {three_days} (younger than 5d)" in lines
    assert f"remove bazel output {six_days} (idle)" in lines

    env.config('[op]\naccount = "example"\n')
    old_idle = env.base(root, "7" * 32)
    rc, lines, err = env.run()
    assert (rc, err, old_idle.exists()) == (0, "", False)
    assert f"remove bazel output {old_idle} (idle)" in lines

    env.config("[agent]\nbazel_base_min_age_days = 0\n")
    rc, _, err = env.run()
    assert rc == 1
    assert "bazel_base_min_age_days must be a positive integer" in err

    env.config("[agent\n")
    rc, _, err = env.run()
    assert (rc, "config cannot be read" in err) == (1, True)


def test_permission_error_vanished_process_and_raced_removal(env: _Env) -> None:
    root = env.root()
    other_uid = env.base(root, "4" * 32, pid="4242\n")
    vanished = env.base(root, "5" * 32, pid="4343\n")

    def fake_kill(pid: int, _sig: int) -> None:
        if pid == 4242:
            raise PermissionError

    env.mp.setattr(os, "kill", fake_kill)
    env.mp.setattr(process_group, "leader_start", Mock(return_value=None))
    rc, lines, err = env.run()
    assert (rc, err, other_uid.is_dir(), vanished.exists()) == (0, "", True, False)
    assert f"keep bazel output {other_uid} (server alive)" in lines
    assert f"remove bazel output {vanished} (idle)" in lines

    raced = env.base(root, "6" * 32)
    env.mp.setattr(bazel_cache, "remove_unused_base", Mock(return_value=False))
    rc, lines, err = env.run()
    assert (rc, err, raced.is_dir()) == (0, "", True)
    assert not any(ln.startswith("remove bazel output") for ln in lines)
