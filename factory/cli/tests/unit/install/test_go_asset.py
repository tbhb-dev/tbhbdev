"""Exercise the Go asset pin against a fixture release."""

import hashlib
import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev.install import go_asset
from tbhbdev.install.model import InstallError

if TYPE_CHECKING:
    from pathlib import Path

BYTES = b"go-command"
ROW: dict[str, object] = {
    "name": "tbhbdev-linux-amd64",
    "sha256": hashlib.sha256(BYTES).hexdigest(),
    "size": len(BYTES),
    "os": ["Linux", "linux"],
    "cpu": ["x86_64", "AMD64"],
}


def manifest(*rows: dict[str, object], version: str = go_asset.GO_RELEASE) -> str:
    return json.dumps({"version": version, "assets": list(rows)})


def test_os_and_cpu_lists_normalize() -> None:
    [asset] = go_asset.parse_manifest(
        manifest({**ROW, "os": ["Linux", "linux", "macOS"], "cpu": ["x86_64", "AMD64"]})
    )

    assert asset.systems == {"linux", "darwin"}
    assert asset.cpus == {"amd64"}


@pytest.mark.parametrize("probe", ["Linux x86_64\n", "linux AMD64"])
def test_the_probe_selects_the_asset(probe: str) -> None:
    assets = go_asset.parse_manifest(manifest(ROW))

    assert go_asset.select(assets, probe).name == "tbhbdev-linux-amd64"


@pytest.mark.parametrize("probe", ["", "Linux", "Plan9 x86_64", "Linux riscv64"])
def test_an_unsupported_platform_fails(probe: str) -> None:
    with pytest.raises(InstallError, match="unsupported platform"):
        go_asset.select(go_asset.parse_manifest(manifest(ROW)), probe)


def test_a_platform_the_release_lacks_fails() -> None:
    assets = go_asset.parse_manifest(manifest(ROW))

    with pytest.raises(InstallError, match="no Go asset for darwin/arm64"):
        go_asset.select(assets, "Darwin arm64")


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        manifest(version="0.0.1"),
        manifest({**ROW, "sha256": "abc"}),
        manifest({**ROW, "size": 0}),
        manifest({**ROW, "os": []}),
        manifest({**ROW, "os": ["plan9"]}),
        manifest({**ROW, "cpu": ["riscv64"]}),
        manifest({"name": "x"}),
        json.dumps({"version": go_asset.GO_RELEASE, "assets": [1]}),
    ],
)
def test_a_bad_manifest_fails(text: str) -> None:
    with pytest.raises(InstallError):
        go_asset.parse_manifest(text)


def test_the_stage_caches_verified_bytes_and_describes_the_transfer(
    tmp_path: Path,
) -> None:
    [asset] = go_asset.parse_manifest(manifest(ROW))

    transfer = go_asset.stage(asset, BYTES, tmp_path)
    again = go_asset.stage(asset, BYTES, tmp_path)

    assert transfer == again
    assert transfer.source.read_bytes() == BYTES
    assert transfer.source.is_relative_to(tmp_path)
    assert str(transfer.destination) == (
        f".local/share/tbhbdev/go/{go_asset.GO_RELEASE}/tbhbdev-linux-amd64"
    )
    assert (transfer.size, transfer.sha256) == (len(BYTES), asset.sha256)


@pytest.mark.parametrize("data", [b"go-command!", b"go-commanD"])
def test_bytes_that_miss_the_manifest_are_not_cached(
    tmp_path: Path, data: bytes
) -> None:
    [asset] = go_asset.parse_manifest(manifest(ROW))

    with pytest.raises(InstallError, match="does not match"):
        go_asset.stage(asset, data, tmp_path)

    assert not list(tmp_path.iterdir())
