import os
import shutil
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from pytest_mock import MockerFixture

from tbhbops import bazel_output_base_reaper as reaper


@pytest.fixture
def output_root(tmp_path: Path, mocker: MockerFixture) -> Path:
    def getpwnam(name: str) -> SimpleNamespace:
        assert name == "agent"
        return SimpleNamespace(pw_dir=str(tmp_path))

    mocker.patch.object(reaper.pwd, "getpwnam", autospec=True, side_effect=getpwnam)
    mocker.patch.multiple(sys, platform="linux")
    root = tmp_path / ".cache" / "bazel" / "_bazel_agent"
    root.mkdir(parents=True)
    return root


def age_base(base: Path) -> None:
    old = time.time() - 4 * 86400
    for directory in (base, base / "server", base / "execroot"):
        if directory.exists():
            os.utime(directory, (old, old))


@pytest.mark.parametrize("live", [False, True])
def test_old_base(
    output_root: Path, capsys: pytest.CaptureFixture[str], live: bool
) -> None:
    base = output_root / "old"
    base.mkdir()
    (base / "payload").write_bytes(b"12345")
    age_base(base)

    assert reaper.main(["--live"] if live else []) == 0

    assert base.exists() is not live
    candidate, summary = capsys.readouterr().out.splitlines()
    action = "removed" if live else "would remove"
    assert f"{action} {base} bytes=5" in candidate
    assert f"candidates=1 bytes=5 removed={int(live)} failed=0" in summary


@pytest.mark.parametrize("fresh", [".", "server", "execroot"])
def test_newest_directory_keeps_base(
    output_root: Path, capsys: pytest.CaptureFixture[str], fresh: str
) -> None:
    base = output_root / "recent"
    (base / "server").mkdir(parents=True)
    (base / "execroot").mkdir()
    age_base(base)
    os.utime(base / fresh, None)

    assert reaper.main(["--live", "--user", "agent"]) == 0
    assert base.exists()
    assert "candidates=0" in capsys.readouterr().out


def test_running_server_keeps_base(output_root: Path) -> None:
    base = output_root / "active"
    server = base / "server"
    server.mkdir(parents=True)
    (server / "server.pid.txt").write_text(str(os.getpid()))
    age_base(base)

    assert reaper.main(["--live"]) == 0
    assert base.exists()


def test_dead_server_does_not_keep_base(
    output_root: Path, mocker: MockerFixture
) -> None:
    base = output_root / "stale"
    server = base / "server"
    server.mkdir(parents=True)
    (server / "server.pid.txt").write_text("42")
    age_base(base)

    def kill(pid: int, signal: int) -> None:
        assert (pid, signal) == (42, 0)
        raise ProcessLookupError

    mocker.patch.object(reaper.os, "kill", autospec=True, side_effect=kill)
    assert reaper.main(["--live"]) == 0
    assert not base.exists()


def test_age_override(output_root: Path) -> None:
    base = output_root / "old"
    base.mkdir()
    age_base(base)

    assert reaper.main(["--live", "--max-age-days", "5"]) == 0
    assert base.exists()
    assert reaper.main(["--live", "--max-age-days", "2"]) == 0
    assert not base.exists()


def test_reserved_directories(
    output_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("install", "cache"):
        directory = output_root / name
        directory.mkdir()
        age_base(directory)

    assert reaper.main(["--live"]) == 0
    assert sorted(path.name for path in output_root.iterdir()) == ["cache", "install"]
    assert "candidates=0" in capsys.readouterr().out


def test_read_only_external_repository(output_root: Path, tmp_path: Path) -> None:
    base = output_root / "old"
    repository = base / "external" / "dependency"
    repository.mkdir(parents=True)
    (repository / "payload").touch()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (base / "external" / "local").symlink_to(elsewhere, target_is_directory=True)
    elsewhere.chmod(0o555)
    repository.chmod(0o555)
    repository.parent.chmod(0o555)
    age_base(base)

    assert reaper.main(["--live"]) == 0
    assert not base.exists()
    assert stat.S_IMODE(elsewhere.stat().st_mode) == 0o555


def test_removal_failure_continues(
    output_root: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    blocked = output_root / "blocked"
    removable = output_root / "removable"
    for base in (blocked, removable):
        base.mkdir()
        age_base(base)
    rmtree = shutil.rmtree

    def remove(path: Path) -> None:
        if path == blocked:
            msg = "removal denied"
            raise PermissionError(msg)
        rmtree(path)

    mocker.patch.object(reaper.shutil, "rmtree", autospec=True, side_effect=remove)

    assert reaper.main(["--live"]) == 1
    assert blocked.exists()
    assert not removable.exists()
    candidate_failure, candidate_success, summary = capsys.readouterr().out.splitlines()
    assert f"failed {blocked} bytes=0" in candidate_failure
    assert "removal denied" in candidate_failure
    assert f"removed {removable} bytes=0" in candidate_success
    assert "candidates=2 bytes=0 removed=1 failed=1" in summary
