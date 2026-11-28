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

OLD_SECONDS = 3 * 86400
YOUNG_SECONDS = 3600


def _set_age(path: Path, seconds: float) -> None:
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))


def _cache_root(home: Path, *, darwin: bool) -> Path:
    rel = "Library/Caches/bazel" if darwin else ".cache/bazel"
    root = home / rel / f"_bazel_{getpass.getuser()}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _setup_env(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    darwin: bool = False,
) -> Path:
    disk = SimpleNamespace(total=100, used=40, free=60)
    monkeypatch.setattr(bazel_cache, "VAR_TMP", isolated_home / "vt")
    monkeypatch.setattr(bazel_servers, "MEMORY_DISK", isolated_home / "shm")
    monkeypatch.setattr(bazel_servers, "listing", Mock(return_value=""))
    monkeypatch.setattr(shutil, "disk_usage", Mock(return_value=disk))
    monkeypatch.setattr(sys, "platform", "darwin" if darwin else "linux")
    return _cache_root(isolated_home, darwin=darwin)


@pytest.mark.parametrize("darwin", [False, True])
def test_old_idle_base_is_removed_on_linux_and_macos(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    darwin: bool,
) -> None:
    root = _setup_env(isolated_home, monkeypatch, darwin=darwin)
    no_pid = root / ("a" * 32)
    dead_pid = root / ("b" * 32)
    no_pid.mkdir()
    (dead_pid / "server").mkdir(parents=True)
    (dead_pid / "server/server.pid.txt").write_text("999999999\n")
    _set_age(no_pid, OLD_SECONDS)
    _set_age(dead_pid, OLD_SECONDS)

    rc = run_agent(["sweep"])
    out, err = capsys.readouterr()

    assert (rc, err) == (0, "")
    assert not no_pid.exists()
    assert not dead_pid.exists()
    assert f"remove bazel output {no_pid} (idle)" in out.splitlines()
    assert f"remove bazel output {dead_pid} (idle)" in out.splitlines()


def test_live_server_and_cmdline_bases_are_kept(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _setup_env(isolated_home, monkeypatch)
    live_pid = root / ("1" * 32)
    cmdline_eq = root / ("2" * 32)
    cmdline_sp = root / ("3" * 32)
    (live_pid / "server").mkdir(parents=True)
    (live_pid / "server/server.pid.txt").write_text(f"{os.getpid()}\n")
    cmdline_eq.mkdir()
    cmdline_sp.mkdir()
    for base in (live_pid, cmdline_eq, cmdline_sp):
        _set_age(base, OLD_SECONDS)
    monkeypatch.setattr(process_group, "leader_start", Mock(return_value="started"))
    uid = os.getuid()
    rows = "\n".join(
        [
            f"{uid} 4001 1 1 bazel --output_base={cmdline_eq} test //...",
            f"{uid} 4002 1 1 bazel --output_base {cmdline_sp} build //...",
        ]
    )
    monkeypatch.setattr(bazel_servers, "listing", Mock(return_value=rows))

    rc = run_agent(["sweep"])
    out, err = capsys.readouterr()

    assert (rc, err) == (0, "")
    assert live_pid.is_dir()
    assert cmdline_eq.is_dir()
    assert cmdline_sp.is_dir()
    assert f"keep bazel output {live_pid} (server alive)" in out.splitlines()
    assert f"keep bazel output {cmdline_eq} (output base in use)" in out.splitlines()
    assert f"keep bazel output {cmdline_sp} (output base in use)" in out.splitlines()


def test_young_base_is_kept(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _setup_env(isolated_home, monkeypatch)
    young = root / ("c" * 32)
    young.mkdir()
    _set_age(young, YOUNG_SECONDS)

    rc = run_agent(["sweep"])
    out, err = capsys.readouterr()

    assert (rc, err) == (0, "")
    assert young.is_dir()
    assert f"keep bazel output {young} (younger than 2d)" in out.splitlines()


def test_install_cache_disk_cache_and_non_hex_names_are_kept(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _setup_env(isolated_home, monkeypatch)
    kept_names = [
        "install",
        "cache",
        "bazel-disk-cache",
        "A" * 32,
        "a" * 31,
        "a" * 33,
        "g" * 32,
        "not-hex-at-all",
    ]
    dirs = [root / name for name in kept_names]
    sibling_disk_cache = root.parent / "bazel-disk-cache"
    dirs.append(sibling_disk_cache)
    for directory in dirs:
        directory.mkdir(parents=True)
        _set_age(directory, OLD_SECONDS)

    rc = run_agent(["sweep"])
    out, err = capsys.readouterr()

    assert (rc, err) == (0, "")
    for directory in dirs:
        assert directory.is_dir()
        assert str(directory) not in out


def test_unreadable_pid_files_are_kept(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _setup_env(isolated_home, monkeypatch)
    no_perm = root / ("d" * 32)
    corrupt = root / ("e" * 32)
    neg_pid = root / ("f" * 32)
    overflow = root / ("0" * 32)
    for base in (no_perm, corrupt, neg_pid, overflow):
        (base / "server").mkdir(parents=True)
    locked_pid = no_perm / "server/server.pid.txt"
    locked_pid.write_text("12345\n")
    locked_pid.chmod(0)
    (corrupt / "server/server.pid.txt").write_text("not-a-pid\n")
    (neg_pid / "server/server.pid.txt").write_text("-1\n")
    (overflow / "server/server.pid.txt").write_text(f"{1 << 80}\n")
    for base in (no_perm, corrupt, neg_pid, overflow):
        _set_age(base, OLD_SECONDS)

    try:
        rc = run_agent(["sweep"])
        out, err = capsys.readouterr()
    finally:
        locked_pid.chmod(0o600)

    assert (rc, err) == (0, "")
    for base in (no_perm, corrupt, neg_pid, overflow):
        assert base.is_dir()
        assert f"keep bazel output {base} (unreadable pid file)" in out.splitlines()


def test_dry_run_lists_removed_and_kept_bases_without_deleting(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _setup_env(isolated_home, monkeypatch)
    old_idle = root / ("a" * 32)
    young = root / ("b" * 32)
    old_idle.mkdir()
    young.mkdir()
    _set_age(old_idle, OLD_SECONDS)
    _set_age(young, YOUNG_SECONDS)

    rc = run_agent(["sweep", "--dry-run"])
    out, err = capsys.readouterr()

    assert (rc, err) == (0, "")
    assert old_idle.is_dir()
    assert young.is_dir()
    lines = out.splitlines()
    assert f"dry-run: remove bazel output {old_idle} (idle)" in lines
    assert f"dry-run: keep bazel output {young} (younger than 2d)" in lines


def _write_config(text: str) -> None:
    path = userconfig.path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_configured_min_age_days_controls_pruning(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _setup_env(isolated_home, monkeypatch)
    _write_config("[agent]\nbazel_base_min_age_days = 5\n")
    three_days = root / ("a" * 32)
    six_days = root / ("b" * 32)
    three_days.mkdir()
    six_days.mkdir()
    _set_age(three_days, 3 * 86400)
    _set_age(six_days, 6 * 86400)

    rc = run_agent(["sweep"])
    out, err = capsys.readouterr()

    assert (rc, err) == (0, "")
    assert three_days.is_dir()
    assert not six_days.exists()
    lines = out.splitlines()
    assert f"keep bazel output {three_days} (younger than 5d)" in lines
    assert f"remove bazel output {six_days} (idle)" in lines


def test_invalid_min_age_days_config_fails_sweep(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _setup_env(isolated_home, monkeypatch)
    _write_config("[agent]\nbazel_base_min_age_days = 0\n")

    rc = run_agent(["sweep"])
    _, err = capsys.readouterr()

    assert rc == 1
    assert "bazel_base_min_age_days must be a positive integer" in err


def test_permission_error_keeps_base_and_vanished_process_removes_it(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _setup_env(isolated_home, monkeypatch)
    other_uid = root / ("4" * 32)
    vanished = root / ("5" * 32)
    for base, pid in ((other_uid, 4242), (vanished, 4343)):
        (base / "server").mkdir(parents=True)
        (base / "server/server.pid.txt").write_text(f"{pid}\n")
        _set_age(base, OLD_SECONDS)

    def fake_kill(pid: int, _sig: int) -> None:
        if pid == 4242:
            raise PermissionError

    monkeypatch.setattr(os, "kill", fake_kill)
    monkeypatch.setattr(process_group, "leader_start", Mock(return_value=None))

    rc = run_agent(["sweep"])
    out, err = capsys.readouterr()

    assert (rc, err) == (0, "")
    assert other_uid.is_dir()
    assert not vanished.exists()
    lines = out.splitlines()
    assert f"keep bazel output {other_uid} (server alive)" in lines
    assert f"remove bazel output {vanished} (idle)" in lines


def test_raced_removal_does_not_report_removed(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _setup_env(isolated_home, monkeypatch)
    raced = root / ("6" * 32)
    raced.mkdir()
    _set_age(raced, OLD_SECONDS)
    monkeypatch.setattr(bazel_cache, "remove_unused_base", Mock(return_value=False))

    rc = run_agent(["sweep"])
    out, err = capsys.readouterr()

    assert (rc, err) == (0, "")
    assert raced.is_dir()
    assert "remove bazel output" not in out


def test_config_without_agent_table_uses_default_min_age_days(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _setup_env(isolated_home, monkeypatch)
    _write_config('[op]\naccount = "example"\n')
    old_idle = root / ("7" * 32)
    old_idle.mkdir()
    _set_age(old_idle, OLD_SECONDS)

    rc = run_agent(["sweep"])
    out, err = capsys.readouterr()

    assert (rc, err) == (0, "")
    assert not old_idle.exists()
    assert f"remove bazel output {old_idle} (idle)" in out.splitlines()


def test_unreadable_config_fails_sweep(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _setup_env(isolated_home, monkeypatch)
    _write_config("[agent\n")

    rc = run_agent(["sweep"])
    _, err = capsys.readouterr()

    assert rc == 1
    assert "config cannot be read" in err
