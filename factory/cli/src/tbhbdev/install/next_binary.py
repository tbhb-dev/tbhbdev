"""Install the pinned `tbhbdev-next` release asset into a directory on the path.

The release manifest is checked for the host's platform with `go_asset`, and
the asset is written to the directory only after its bytes match the
manifest. An install whose binary already has the manifest's digest changes
nothing, and an unreachable release skips the step with a warning.
"""

import hashlib
import os
import platform
import shutil
import stat
import sys
from typing import TYPE_CHECKING

import httpx2

from tbhbdev.install import go_asset
from tbhbdev.install.model import PROG, InstallError

if TYPE_CHECKING:
    from pathlib import Path

NAME = "tbhbdev-next"
LABEL = "next-binary"
MODE = 0o755
RELEASE_URL = (
    f"https://github.com/tbhb-dev/tbhbdev/releases/download/v{go_asset.GO_RELEASE}"
)
TIMEOUT = httpx2.Timeout(60.0, connect=10.0)


def fetch(url: str) -> bytes:
    """The bytes at the release URL."""
    response = httpx2.get(url, timeout=TIMEOUT, follow_redirects=True)
    response.raise_for_status()
    return response.content


def in_place(path: Path, asset: go_asset.Asset) -> bool:
    """Whether PATH already holds ASSET with its executable mode."""
    return (
        path.is_file()
        and stat.S_IMODE(path.stat().st_mode) == MODE
        and hashlib.sha256(path.read_bytes()).hexdigest() == asset.sha256
    )


def install_next(directory: Path, *, dry_run: bool) -> int:
    """Write the release's `tbhbdev-next` for this host into DIRECTORY.

    Nothing changes when the file there already matches the manifest.
    """
    path = directory / NAME
    try:
        manifest = fetch(f"{RELEASE_URL}/manifest.json").decode()
        probe = f"{platform.system()} {platform.machine()}"
        asset = go_asset.select(go_asset.parse_manifest(manifest), probe)
        if in_place(path, asset):
            print(f"{LABEL}: {path} is up to date")
            return 0
        if dry_run:
            print(f"{LABEL}: would write {path}")
            return 0
        staged = go_asset.stage(
            asset, fetch(f"{RELEASE_URL}/{asset.name}"), directory.parent / "go"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{NAME}.{os.getpid()}.tmp")
        shutil.copyfile(staged.source, tmp)
        tmp.chmod(MODE)
        tmp.replace(path)
    except httpx2.HTTPError as exc:
        # An unreachable release is no reason to fail the other install steps;
        # the next install tries again. Bad bytes and write failures do fail.
        print(f"{LABEL}: release not reachable, skipped: {exc!r}", file=sys.stderr)
        return 0
    except (InstallError, OSError, ValueError) as exc:
        print(f"{PROG}: {LABEL}: cannot install {path}: {exc}", file=sys.stderr)
        return 1
    print(f"{LABEL}: wrote {path}")
    return 0
