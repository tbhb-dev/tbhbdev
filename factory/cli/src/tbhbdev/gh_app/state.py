"""Persist GitHub App token and cooldown state on disk."""

import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from tbhbdev.gh_app.runtime import fill
from tbhbdev.support.timestamps import utc_z

# Eleven digits reach the year 5138, which datetime still formats.
EPOCH_PATTERN = re.compile(r"[0-9]{1,11}", re.ASCII)
REUSE_MARGIN = 600
ALL_REPOS_DIR = "+all"
HOSTS_FILE = "hosts.yml"
SLUG_FILE = "app-slug"
EXPIRES_FILE = "expires-at"


def parse_epoch(text: str | None) -> int | None:
    """The epoch TEXT holds, or None when it isn't whole seconds."""
    if text is None:
        return None
    stripped = text.strip()
    if not EPOCH_PATTERN.fullmatch(stripped):
        return None
    return int(stripped)


def cooldown_path(state: Path, app: str) -> Path:
    return state / "cooldown" / app


def cooldown_until(text: str | None, now: int) -> int | None:
    """The epoch an active cooldown lasts until, or None when there isn't one."""
    until = parse_epoch(text)
    if until is None or until <= now:
        return None
    return until


def reusable(expires: str | None, now: int, *, fresh: bool) -> bool:
    if fresh:
        return False
    epoch = parse_epoch(expires)
    return epoch is not None and epoch - now > REUSE_MARGIN


def utc(epoch: int) -> str:
    return utc_z(datetime.fromtimestamp(epoch, UTC))


def cooldown_message(until: int) -> str:
    return f"cooldown until {utc(until)}"


def render_hosts(app: str, token: str) -> str:
    user = f'"{app}[bot]"'
    return (
        "github.com:\n"
        "    users:\n"
        f"        {user}:\n"
        f"            oauth_token: {token}\n"
        "    git_protocol: https\n"
        f"    oauth_token: {token}\n"
        f"    user: {user}\n"
    )


def read_text(path: Path) -> str | None:
    try:
        return path.read_bytes().decode()
    except OSError:
        return None


def write_file(path: Path, text: str) -> None:
    """Write TEXT to PATH, owner-only, so that no reader sees it half-written."""
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        fill(handle, text)
        Path(temp).replace(path)
        sync_dir(path.parent)
    except BaseException:
        # After the rename the temp file is gone, and a failed cleanup must not
        # hide the error that brought us here.
        Path(temp).unlink(missing_ok=True)
        raise


def sync_dir(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def make_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
