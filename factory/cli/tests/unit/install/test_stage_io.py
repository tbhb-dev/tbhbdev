"""Stage a release asset from a local release directory in a temporary home."""

import hashlib
import json
import os
import platform
import stat
import subprocess
import tempfile
from pathlib import Path

import pytest

from tbhbdev.install import stage

COMMIT = "0123456789abcdef" * 2 + "01234567"
VERSION = "0.0.0-0123456789ab"
SCRIPT = """#!/bin/sh
test "$*" = "--version --json" || exit 2
echo '{"schema_version":1,"version":"%s","commit":""}'
"""


@pytest.fixture
def release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A release directory holding a manifest and the asset for a fake linux/amd64."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    return write(tmp_path / "release", VERSION)


def write(root: Path, version: str, *, digest: str | None = None) -> Path:
    root.mkdir(exist_ok=True)
    data = (SCRIPT % version).encode()
    (root / "tbhbdev-next_linux_amd64").write_bytes(data)
    digest = digest or hashlib.sha256(data).hexdigest()
    (root / "SHA256SUMS").write_text(f"{digest}  tbhbdev-next_linux_amd64\n")
    return root


@pytest.mark.parametrize(
    ("system", "machine", "name"),
    [
        ("Darwin", "arm64", "tbhbdev-next_darwin_arm64"),
        ("Darwin", "x86_64", "tbhbdev-next_darwin_amd64"),
        ("Linux", "aarch64", "tbhbdev-next_linux_arm64"),
    ],
)
def test_asset_name_covers_each_platform(system: str, machine: str, name: str) -> None:
    assert stage.asset_name(system, machine) == name


@pytest.mark.parametrize(
    ("system", "machine"), [("Windows", "AMD64"), ("Linux", "riscv64")]
)
def test_unsupported_platform_fails(
    release: Path, monkeypatch: pytest.MonkeyPatch, system: str, machine: str
) -> None:
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    with pytest.raises(stage.StageError, match="unsupported"):
        stage.stage(COMMIT, release.as_uri())


def test_staged_executable_reports_the_expected_stamp(release: Path) -> None:
    executable = stage.stage(COMMIT, release.as_uri())
    assert executable.stat().st_mode & stat.S_IXUSR
    assert executable.parent.parent == Path(os.environ["HOME"])
    done = subprocess.run(
        [executable, "--version", "--json"], capture_output=True, text=True, check=True
    )
    assert json.loads(done.stdout)["version"] == VERSION


@pytest.mark.parametrize("commit", ["abc", "G" * 40])
def test_bad_commit_fails(release: Path, commit: str) -> None:
    with pytest.raises(stage.StageError, match="commit"):
        stage.stage(commit, release.as_uri())


def test_missing_download_fails_and_leaves_nothing(release: Path) -> None:
    (release / "tbhbdev-next_linux_amd64").unlink()
    with pytest.raises(stage.StageError, match="download"):
        stage.stage(COMMIT, release.as_uri())
    assert list(Path(os.environ["HOME"]).glob("tbhbdev-stage-*")) == []


def test_wrong_checksum_fails(release: Path) -> None:
    write(release, VERSION, digest="0" * 64)
    with pytest.raises(stage.StageError, match="checksum"):
        stage.stage(COMMIT, release.as_uri())


def test_unlisted_asset_fails(release: Path) -> None:
    (release / "SHA256SUMS").write_text("")
    with pytest.raises(stage.StageError, match="checksum"):
        stage.stage(COMMIT, release.as_uri())


def test_wrong_commit_fails(release: Path) -> None:
    write(release, "0.0.0-ffffffffffff")
    with pytest.raises(stage.StageError, match="stamp"):
        stage.stage(COMMIT, release.as_uri())


def test_unrunnable_asset_fails(release: Path) -> None:
    data = b"not an executable"
    (release / "tbhbdev-next_linux_amd64").write_bytes(data)
    (release / "SHA256SUMS").write_text(
        f"{hashlib.sha256(data).hexdigest()}  tbhbdev-next_linux_amd64\n"
    )
    with pytest.raises(stage.StageError, match="stamp"):
        stage.stage(COMMIT, release.as_uri())
