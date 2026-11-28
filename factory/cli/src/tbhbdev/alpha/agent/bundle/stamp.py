"""Record once per tool kind which build served a hook in a launch run."""

from __future__ import annotations

import os
import re
from contextlib import suppress
from importlib import metadata
from pathlib import Path
lazy from collections.abc import Sequence

import tbhbdev
from tbhbdev import version

LOG_ENV = "TBHBDEV_RUN_LOG"
DIR_ENV = "TBHBDEV_RUN_STAMP_DIR"

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_TWO_WORD = frozenset(
    {
        "agent",
        "brief",
        "host",
        "identity",
        "issue",
        "monorepo",
        "pr",
        "repo",
        "review",
    }
)


def _kind(argv: Sequence[str]) -> str | None:
    args = argv[1:] if len(argv) > 1 and argv[0] == "alpha" else argv
    if not args or not _WORD.fullmatch(args[0]):
        return None
    first = args[0]
    if first in _TWO_WORD and len(args) > 1 and _WORD.fullmatch(args[1]):
        return f"{first} {args[1]}"
    return first


def _commit() -> str:
    try:
        dist = metadata.distribution(version.NAME)
    except metadata.PackageNotFoundError:
        return version.identity(None, version.build_module())
    return version.identity(dist.read_text("direct_url.json"), version.build_module())


def record(argv: Sequence[str]) -> None:
    """Append one build line to the run log on the first call of each tool kind."""
    log = os.environ.get(LOG_ENV)
    directory = os.environ.get(DIR_ENV)
    if not log or not directory:
        return
    kind = _kind(argv)
    if kind is None:
        return
    with suppress(OSError):
        markers = Path(directory)
        markers.mkdir(mode=0o700, parents=True, exist_ok=True)
        marker = markers / kind.replace(" ", ".")
        try:
            fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return
        os.close(fd)
        line = f"hook-build: kind={kind} commit={_commit()} module={tbhbdev.__file__}\n"
        out_fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(out_fd, "a", encoding="utf-8") as out:
            out.write(line)
