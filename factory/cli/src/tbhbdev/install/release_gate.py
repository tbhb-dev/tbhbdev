"""Gate the publish of the skeleton release.

The release workflow runs this before it uploads, and again on the draft before
it publishes. It fails a stale pin (the Go release the installer pins is not
the version being published), a tag or draft on another commit, and a draft
whose assets are not the nine release files, each fully uploaded at its local
size. A retry on the same commit passes at every step. It prints `new`, `draft`
or `published`.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tbhbdev.install import go_asset
from tbhbdev.install.model import InstallError

if TYPE_CHECKING:
    from tbhbdev.support.json import JSON

ASSETS = frozenset(
    {
        "SHA256SUMS",
        "tbhbdev-next_darwin_amd64",
        "tbhbdev-next_darwin_arm64",
        "tbhbdev-next_linux_amd64",
        "tbhbdev-next_linux_arm64",
        "tbhbdev-next-content_darwin_amd64",
        "tbhbdev-next-content_darwin_arm64",
        "tbhbdev-next-content_linux_amd64",
        "tbhbdev-next-content_linux_arm64",
    }
)


def check(
    version: str,
    commit: str,
    sizes: dict[str, int],
    tag_commit: str | None,
    release: JSON | None,
) -> str:
    """The state of the release, or InstallError for what must not publish."""
    if version != go_asset.GO_RELEASE:
        message = f"stale pin: the installer pins {go_asset.GO_RELEASE}, not {version}"
        raise InstallError(message)
    if tag_commit not in {None, commit}:
        message = f"the tag is on {tag_commit}, not {commit}"
        raise InstallError(message)
    if release is None:
        return "new"
    if release["targetCommitish"] != commit:
        message = f"the release targets {release['targetCommitish']}, not {commit}"
        raise InstallError(message)
    uploaded = {
        row["name"]: (row["size"], row["state"])
        for row in cast("list[JSON]", release["assets"])
    }
    if uploaded != {name: (size, "uploaded") for name, size in sizes.items()}:
        message = f"incomplete release assets: {sorted(map(str, uploaded))}"
        raise InstallError(message)
    return "draft" if release["isDraft"] else "published"


def main(argv: list[str]) -> int:
    """Print the release state for the files in a directory, or exit 1."""
    parser = argparse.ArgumentParser(prog="release_gate")
    parser.add_argument("version")
    parser.add_argument("commit")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--tag-commit")
    parser.add_argument("--release", type=Path)
    args = parser.parse_args(argv)
    try:
        sizes = {name: (args.directory / name).stat().st_size for name in ASSETS}
        release = json.loads(args.release.read_text()) if args.release else None
        state = check(args.version, args.commit, sizes, args.tag_commit, release)
    except (InstallError, OSError, ValueError, KeyError) as exc:
        sys.stderr.write(f"release gate: {exc}\n")
        return 1
    sys.stdout.write(f"{state}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
