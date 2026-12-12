"""Tests for the tbhbdev-next install step."""

import hashlib
import stat
from typing import TYPE_CHECKING

import httpx2

from tbhbdev.gh_app import shim as gh_shim
from tbhbdev.install import next_binary

if TYPE_CHECKING:
    import pytest
    from pytest_mock import MockerFixture

    from tbhbdev.testing.builders.install_world import World

MANIFEST_URL = f"{next_binary.RELEASE_URL}/SHA256SUMS"


def test_install_puts_the_verified_release_asset_on_the_path(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    del world
    path = gh_shim.bin_dir() / "tbhbdev-next"
    digest = next_binary.fetch(MANIFEST_URL).decode().split()[0]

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
    digest = next_binary.fetch(MANIFEST_URL).decode().split()[0]

    assert next_binary.install_next(gh_shim.bin_dir(), dry_run=False) == 0

    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest


def test_install_fails_on_bytes_that_miss_the_manifest(
    world: World, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    del world
    served = next_binary.fetch

    def fetch(url: str) -> bytes:
        return served(url) if url == MANIFEST_URL else b"tampered"

    mocker.patch.object(next_binary, "fetch", autospec=True, side_effect=fetch)

    assert next_binary.install_next(gh_shim.bin_dir(), dry_run=False) == 1

    assert "does not match the release manifest" in capsys.readouterr().err
    assert not (gh_shim.bin_dir() / "tbhbdev-next").exists()


def test_install_fails_when_the_directory_cannot_be_made(world: World) -> None:
    del world
    directory = gh_shim.bin_dir()
    directory.parent.mkdir(parents=True)
    directory.write_text("in the way")

    assert next_binary.install_next(directory, dry_run=False) == 1


def test_install_skips_an_unreachable_release(
    world: World, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    del world
    mocker.patch.object(
        next_binary,
        "fetch",
        autospec=True,
        side_effect=httpx2.ConnectError("offline"),
    )

    assert next_binary.install_next(gh_shim.bin_dir(), dry_run=False) == 0

    assert "skipped" in capsys.readouterr().err
    assert not gh_shim.bin_dir().exists()


def test_install_fails_on_a_missing_release_and_keeps_the_binary(
    world: World, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    del world
    path = gh_shim.bin_dir() / "tbhbdev-next"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"old")
    request = httpx2.Request("GET", MANIFEST_URL)
    mocker.patch.object(
        next_binary,
        "fetch",
        autospec=True,
        side_effect=httpx2.HTTPStatusError(
            "404", request=request, response=httpx2.Response(404, request=request)
        ),
    )

    assert next_binary.install_next(gh_shim.bin_dir(), dry_run=False) == 1

    assert "release file missing" in capsys.readouterr().err
    assert path.read_bytes() == b"old"


def test_install_skips_a_server_error(
    world: World, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    del world
    request = httpx2.Request("GET", MANIFEST_URL)
    mocker.patch.object(
        next_binary,
        "fetch",
        autospec=True,
        side_effect=httpx2.HTTPStatusError(
            "503", request=request, response=httpx2.Response(503, request=request)
        ),
    )

    assert next_binary.install_next(gh_shim.bin_dir(), dry_run=False) == 0

    assert "skipped" in capsys.readouterr().err


def test_fetch_returns_the_bytes_of_a_successful_response(
    mocker: MockerFixture,
) -> None:
    response = httpx2.Response(
        200, content=b"release-bytes", request=httpx2.Request("GET", MANIFEST_URL)
    )
    get = mocker.patch.object(httpx2, "get", autospec=True, return_value=response)

    assert next_binary.fetch(MANIFEST_URL) == b"release-bytes"

    get.assert_called_once_with(
        MANIFEST_URL, timeout=next_binary.TIMEOUT, follow_redirects=True
    )
