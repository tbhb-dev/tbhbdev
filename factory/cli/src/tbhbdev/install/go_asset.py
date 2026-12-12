"""Select and transfer the pinned Go command for the run host.

A release manifest lists one asset per platform, each with a SHA-256 and a
size. The run host's platform comes from `uname -sm` over the transport. The
selected asset is checked against the manifest before it is cached, and its
transfer metadata names the cache file and where it lands on the host.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, cast

from tbhbdev.install.model import InstallError

if TYPE_CHECKING:
    from pathlib import Path

GO_RELEASE = "0.1.0"
PROBE = ("uname", "-sm")
REMOTE_ROOT = PurePosixPath(".local/share/tbhbdev/go")

OS_NAMES = {"linux": "linux", "darwin": "darwin", "macos": "darwin"}
CPU_NAMES = {
    "x86_64": "amd64",
    "x64": "amd64",
    "amd64": "amd64",
    "aarch64": "arm64",
    "arm64": "arm64",
}
SHA256 = re.compile(r"[0-9a-f]{64}")
ASSET_NAME = re.compile(r"tbhbdev-next_([a-z]+)_([a-z0-9]+)")


@dataclass(frozen=True)
class Asset:
    """One release file and the platforms it runs on."""

    name: str
    sha256: str
    size: int
    systems: frozenset[str]
    cpus: frozenset[str]


@dataclass(frozen=True)
class Transfer:
    """What to send to the run host: the cached file and its remote path."""

    source: Path
    destination: PurePosixPath
    size: int
    sha256: str


def normalize(names: object, table: dict[str, str], kind: str) -> frozenset[str]:
    """Map each name in a list to its canonical spelling.

    Case does not matter, repeats collapse, and a name outside TABLE fails.
    """
    if not isinstance(names, list) or not names:
        message = f"manifest {kind} list must be a non-empty list"
        raise InstallError(message)
    known = {str(name).strip().lower() for name in cast("list[object]", names)}
    if unknown := sorted(known - table.keys()):
        message = f"unsupported {kind}: {', '.join(unknown)}"
        raise InstallError(message)
    return frozenset(table[name] for name in known)


def parse_manifest(text: str) -> list[Asset]:
    """The assets of the pinned release, or InstallError for a bad manifest."""
    try:
        data = json.loads(text)
        if data["version"] != GO_RELEASE:
            message = f"manifest is for {data['version']}, not {GO_RELEASE}"
            raise InstallError(message)
        assets = [
            Asset(
                name=row["name"],
                sha256=row["sha256"],
                size=row["size"],
                systems=normalize(row["os"], OS_NAMES, "OS"),
                cpus=normalize(row["cpu"], CPU_NAMES, "CPU"),
            )
            for row in data["assets"]
        ]
    except (ValueError, KeyError, TypeError) as exc:
        message = f"bad Go release manifest: {exc!r}"
        raise InstallError(message) from exc
    for asset in assets:
        if not SHA256.fullmatch(asset.sha256) or asset.size <= 0:
            message = f"bad digest or size for {asset.name}"
            raise InstallError(message)
    return assets


def parse_sums(text: str) -> list[Asset]:
    """The assets listed in a release's `SHA256SUMS`, or InstallError.

    Each line is `digest  tbhbdev-next_OS_CPU`. The file carries no sizes, so
    each asset has size 0 until its bytes are fetched.
    """
    assets = []
    for line in text.splitlines():
        digest, _, name = line.partition("  ")
        match = ASSET_NAME.fullmatch(name)
        if not match or not SHA256.fullmatch(digest):
            message = f"bad SHA256SUMS line: {line!r}"
            raise InstallError(message)
        system, cpu = match.groups()
        assets.append(
            Asset(
                name=name,
                sha256=digest,
                size=0,
                systems=normalize([system], OS_NAMES, "OS"),
                cpus=normalize([cpu], CPU_NAMES, "CPU"),
            )
        )
    return assets


def select(assets: list[Asset], probe_output: str) -> Asset:
    """The asset for the host that printed PROBE_OUTPUT, or InstallError."""
    try:
        system, cpu = probe_output.split()
        system, cpu = OS_NAMES[system.lower()], CPU_NAMES[cpu.lower()]
    except (ValueError, KeyError) as exc:
        message = f"unsupported platform: {probe_output.strip()!r}"
        raise InstallError(message) from exc
    for asset in assets:
        if system in asset.systems and cpu in asset.cpus:
            return asset
    message = f"no Go asset for {system}/{cpu}"
    raise InstallError(message)


def stage(asset: Asset, data: bytes, cache: Path) -> Transfer:
    """Check DATA against ASSET, keep it under CACHE, and describe its transfer."""
    if len(data) != asset.size or hashlib.sha256(data).hexdigest() != asset.sha256:
        message = f"{asset.name} does not match the release manifest"
        raise InstallError(message)
    path = cache / GO_RELEASE / asset.sha256 / asset.name
    if not path.is_file() or path.read_bytes() != data:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return Transfer(
        source=path,
        destination=REMOTE_ROOT / GO_RELEASE / asset.name,
        size=asset.size,
        sha256=asset.sha256,
    )
