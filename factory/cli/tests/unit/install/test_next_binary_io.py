"""Tests for the tbhbdev-next install step."""

import hashlib
import json
import stat
from typing import TYPE_CHECKING

import httpx2
import pytest

from tbhbdev.gh_app import shim as gh_shim
from tbhbdev.install import next_binary

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tbhbdev.testing.builders.install_world import World

MANIFEST_URL = f"{next_binary.RELEASE_URL}/manifest.json"


def test_install_puts_the_verified_release_asset_on_the_path(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    del world
    path = gh_shim.bin_dir() / "tbhbdev-next"
    digest = json.loads(next_binary.fetch(MANIFEST_URL))["assets"][0]["sha256"]

    assert next_binary.install_next(gh_shim.bin_dir(), dry_run=False) == 0

    assert capsys.readouterr().out == f"next-binary: wrote {path}\n"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    assert stat.S_IMODE(path.stat().st_mode) == 0o755


def test_second_install_leaves_the_binary_in_place(
    world: World, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    del world
    path = gh_shim.bin_dir() / "tbhbdev-next"
    assert next_binary.install_next(gh_shim.bin_dir(), dry_run=False) == 0
    first = path.stat()
    fetch = mocker.patch.object(
        next_binary, "fetch", autospec=True, side_effect=next_binary.fetch
    )
    capsys.readouterr()

    assert next_binary.install_next(gh_shim.bin_dir(), dry_run=False) == 0

    assert capsys.readouterr().out == f"next-binary: {path} is up to date\n"
    assert (path.stat().st_ino, path.stat().st_mtime_ns) == (
        first.st_ino,
        first.st_mtime_ns,
    )
    assert fetch.call_args_list == [mocker.call(MANIFEST_URL)]


def test_dry_run_lists_the_step_and_writes_nothing(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    del world

    assert next_binary.install_next(gh_shim.bin_dir(), dry_run=True) == 0

    path = gh_shim.bin_dir() / "tbhbdev-next"
    assert capsys.readouterr().out == f"next-binary: would write {path}\n"
    assert not gh_shim.bin_dir().parent.exists()


def test_install_replaces_a_stale_binary(world: World) -> None:
    del world
    path = gh_shim.bin_dir() / "tbhbdev-next"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"old")
    digest = json.loads(next_binary.fetch(MANIFEST_URL))["assets"][0]["sha256"]

    assert next_binary.install_next(gh_shim.bin_dir(), dry_run=False) == 0

    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest


@pytest.mark.parametrize(
    ("fail", "message"),
    [
        (b"tampered", "does not match the release manifest"),
        (OSError("offline"), "offline"),
        (httpx2.ConnectError("offline"), "offline"),
    ],
)
def test_install_fails_without_writing_a_binary_it_cannot_verify(
    world: World,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    fail: bytes | Exception,
    message: str,
) -> None:
    del world
    served = next_binary.fetch

    def fetch(url: str) -> bytes:
        if isinstance(fail, Exception):
            raise fail
        return served(url) if url == MANIFEST_URL else fail

    mocker.patch.object(next_binary, "fetch", autospec=True, side_effect=fetch)

    assert next_binary.install_next(gh_shim.bin_dir(), dry_run=False) == 1

    assert message in capsys.readouterr().err
    assert not (gh_shim.bin_dir() / "tbhbdev-next").exists()
