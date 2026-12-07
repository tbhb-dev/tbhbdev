"""Git commands and the GitHub `tbhb-dev` origin check."""

import re
import subprocess  # nosec B404
lazy from pathlib import Path

STATE_DIRECTORY = "tbhbdev-state"

# git@github.com:tbhb-dev/x, ssh://git@github.com/tbhb-dev/x(.git) and
# https://github.com/tbhb-dev/x, with an optional user, port and trailing slash,
# and whitespace around it.
#
# One POSIX ERE serves both checks, so they can't drift. The identity git hook
# shims, which have to work without tbhbdev, grep a whole origin with it under
# LC_ALL=C. Python matches a whole origin against it, with [:space:] spelled \s,
# under re.ASCII so the classes and the case folding are the C locale's.
TBHB_DEV_ORIGIN_ERE = (
    r"[[:space:]]*"
    r"((https|ssh|git\+ssh)://([^@/[:space:]]+@)?(ssh\.)?github\.com(:[0-9]+)?/"
    r"|[^@/:[:space:]]+@github\.com:)tbhb-dev/[^/[:space:]]+/?"
    r"[[:space:]]*"
)
TBHB_DEV_ORIGIN = re.compile(
    TBHB_DEV_ORIGIN_ERE.replace("[:space:]", r"\s"), re.IGNORECASE | re.ASCII
)


def git(
    *args: str, cwd: Path | None = None, executable: str = "git"
) -> tuple[int, str]:
    """Run git; return its exit code and stdout without trailing newlines.

    A `cwd` that no longer exists is exit 128, git's own status for a
    directory it can't use.
    """
    try:
        result = subprocess.run(  # nosec B603 B607
            [executable, *args],
            capture_output=True,
            text=True,
            cwd=cwd,
            check=False,
        )
    except OSError:
        return 128, ""
    return result.returncode, result.stdout.strip("\n")


def is_tbhb_dev_url(url: str) -> bool:
    """Whether a remote URL names a repository of the GitHub tbhb-dev org."""
    return TBHB_DEV_ORIGIN.fullmatch(url) is not None


def in_tbhb_dev(cwd: Path | None = None) -> bool:
    """Whether `cwd` is in a repository whose origin is a tbhb-dev repository."""
    code, url = git("remote", "get-url", "--push", "origin", cwd=cwd)
    return code == 0 and is_tbhb_dev_url(url)
