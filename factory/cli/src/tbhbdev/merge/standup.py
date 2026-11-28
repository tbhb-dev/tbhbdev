"""Measure the merges on main in a window from log lines and closed PR times."""

import re
from dataclasses import dataclass, replace
from datetime import datetime

_PR = re.compile(r"#(\d+)\)?$")
_INSERTIONS = re.compile(r"(\d+) insertion")
_DELETIONS = re.compile(r"(\d+) deletion")


@dataclass(frozen=True)
class Merge:
    """One first-parent commit on main with its size and pull request."""

    repo: str
    sha: str
    when: datetime
    subject: str
    add: int
    del_: int
    pr: int | None


def parse_log(repo: str, text: str) -> list[Merge]:
    """Parse `git log --first-parent --format=@%H%x09%cI%x09%s --shortstat`."""
    rows: list[Merge] = []
    for line in text.splitlines():
        if line.startswith("@"):
            sha, when, subject = line[1:].split("\t", 2)
            match = _PR.search(subject)
            rows.append(
                Merge(
                    repo=repo,
                    sha=sha[:8],
                    when=datetime.fromisoformat(when),
                    subject=subject,
                    add=0,
                    del_=0,
                    pr=int(match.group(1)) if match else None,
                )
            )
        elif "changed" in line and rows:
            added = _INSERTIONS.search(line)
            deleted = _DELETIONS.search(line)
            rows[-1] = replace(
                rows[-1],
                add=int(added.group(1)) if added else 0,
                del_=int(deleted.group(1)) if deleted else 0,
            )
    return rows


def merges_in_window(
    rows: list[Merge],
    start: datetime,
    end: datetime,
    closed: dict[int, dict[str, str]],
) -> list[Merge]:
    """Keep rows merged in [start, end), using GitHub's merged time for tbhbdev."""
    kept: list[Merge] = []
    for merge in rows:
        merged_at = closed.get(merge.pr, {}).get("merged_at") if merge.pr else None
        row = merge
        if merge.repo == "tbhbdev" and merged_at:
            row = replace(merge, when=datetime.fromisoformat(merged_at))
        if start <= row.when < end:
            kept.append(row)
    return kept
