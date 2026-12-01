"""Refuse a build when an open pull request changes a file it touches."""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from datetime import datetime, timedelta

type Overlap = tuple[int, str, list[str]]

_TOUCHES = re.compile(r"^Touches:(.*)$", re.MULTILINE)
_NOTE = re.compile(r"\([^)]*\)?|\[[^\]]*\]?")
_PATH = re.compile(r"[A-Za-z0-9._\-/@+]+")
_LISTING = re.compile(r"BUILD(\.bazel)?|.*\.lock")


@dataclass(frozen=True)
class PullRequest:
    """A pull request as the overlap check sees it."""

    title: str
    files: Collection[str]
    state: str
    updated_at: datetime


@dataclass(frozen=True)
class Overlaps:
    """Overlaps that refuse the build and shared-file overlaps that only warn."""

    refusals: list[Overlap]
    notes: list[Overlap]

    @property
    def refused(self) -> bool:
        return bool(self.refusals)

    @property
    def message(self) -> str:
        """Name each open pull request and the touched files it changes."""
        return "\n".join(
            f"PR #{pr} ({title}) changes: {', '.join(files)}"
            for pr, title, files in self.refusals
        )


def parse_touches(brief_text: str) -> list[str]:
    """Read the paths on the first line that starts with `Touches:`."""
    found = _TOUCHES.search(brief_text)
    if found is None:
        msg = "brief has no line starting with 'Touches:'"
        raise ValueError(msg)
    line = found.group(1)
    note = _NOTE.search(line)
    if note is not None:
        msg = f"Touches line has text that is not a path: {note.group()}"
        raise ValueError(msg)
    tokens = line.replace("`", "").replace(",", " ").split()
    for token in tokens:
        if _PATH.fullmatch(token) is None:
            msg = f"Touches line has text that is not a path: {token}"
            raise ValueError(msg)
    return tokens


def overlaps(
    touches: Collection[str],
    open_prs: Mapping[int, tuple[str, Collection[str]]],
) -> Overlaps:
    """Find open pull requests that change a touched file, matching whole paths."""
    files = {path for path in touches if not path.endswith("/")}
    refusals: list[Overlap] = []
    notes: list[Overlap] = []
    for pr, (title, changed) in sorted(open_prs.items()):
        shared = sorted(files.intersection(changed))
        listing = [p for p in shared if _LISTING.fullmatch(p.rsplit("/", 1)[-1])]
        real = [p for p in shared if p not in listing]
        if real:
            refusals.append((pr, title, real))
        if listing:
            notes.append((pr, title, listing))
    return Overlaps(refusals, notes)


def live_prs(
    prs: Mapping[int, PullRequest], now: datetime, max_age: timedelta
) -> tuple[dict[int, tuple[str, Collection[str]]], list[str]]:
    """Keep open, recently updated pull requests and say why the rest were skipped."""
    live: dict[int, tuple[str, Collection[str]]] = {}
    skipped: list[str] = []
    for pr, pull in sorted(prs.items()):
        age = now - pull.updated_at
        if pull.state != "open":
            skipped.append(f"PR #{pr} skipped: {pull.state}")
        elif age > max_age:
            skipped.append(f"PR #{pr} skipped: stale, last updated {age.days} days ago")
        else:
            live[pr] = (pull.title, pull.files)
    return live, skipped
