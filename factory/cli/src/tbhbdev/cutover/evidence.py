"""Read loop and workflow extracts and `pr_ended` events, once each."""

import json
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from tbhbdev.support.json import JSON

SOURCES = ("loop", "workflow")
ID_FIELDS = ("workflow", "run", "event")


@dataclass(frozen=True)
class Extract:
    """One admission as one source saw it.

    `key` is the full merge key: repo, issue, branch and head commit. `links`
    names the joint passes this source holds evidence for.
    """

    source: str
    workflow: str
    run: str
    event: str
    key: tuple[str, str, str, str]
    at: int
    exposure: float
    predicted: float | None
    guards: int
    links: frozenset[str]


@dataclass(frozen=True)
class Ended:
    """A skeleton `pr_ended` event: whether the pull request merged and escaped."""

    run: str
    event: str
    at: int
    merged: bool
    escaped_at: int | None


@dataclass(frozen=True)
class Evidence:
    """The deduplicated evidence, and how many records each id field dropped."""

    extracts: tuple[Extract, ...]
    ended: dict[str, Ended]
    duplicates: Counter[str]


def _extract(row: JSON) -> Extract:
    source = str(row["source"])
    if source not in SOURCES:
        msg = f"unknown source {source!r}"
        raise ValueError(msg)
    key = tuple(str(row[name]) for name in ("repo", "issue", "branch", "sha"))
    predicted = cast("float | None", row.get("predicted"))
    return Extract(
        source,
        str(row["workflow"]),
        str(row["run"]),
        str(row["event"]),
        (key[0], key[1], key[2], key[3]),
        cast("int", row["at"]),
        float(cast("float", row.get("exposure", 0))),
        None if predicted is None else float(predicted),
        cast("int", row.get("guards", 0)),
        frozenset(map(str, cast("list[str]", row.get("links", [])))),
    )


def _ended(row: JSON) -> Ended:
    return Ended(
        str(row["run"]),
        str(row["event"]),
        cast("int", row["at"]),
        bool(row["merged"]),
        cast("int | None", row.get("escaped_at")),
    )


def load(paths: Iterable[Path]) -> Evidence:
    """Read JSON lines of `extract` and `pr_ended` records from PATHS.

    The result does not depend on the order of the files or of the lines.
    A record whose workflow, run or event id an earlier record of the same
    source already used is dropped and counted, so replays count it once.
    """
    extracts: list[Extract] = []
    ended: list[Ended] = []
    for path in paths:
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = cast("JSON", json.loads(line))
                if row["kind"] == "extract":
                    extracts.append(_extract(row))
                else:
                    ended.append(_ended(row))
            except (KeyError, TypeError, ValueError) as exc:
                msg = f"{path}:{number}: bad record: {type(exc).__name__}: {exc}"
                raise ValueError(msg) from exc
    duplicates: Counter[str] = Counter()
    seen: set[tuple[str, str, str]] = set()
    kept: list[Extract] = []
    for item in sorted(extracts, key=lambda e: (e.at, e.source, e.event, e.run)):
        ids = [(item.source, name, getattr(item, name)) for name in ID_FIELDS]
        if any(i in seen for i in ids):
            duplicates.update(i[1] for i in ids if i in seen)
            continue
        seen.update(ids)
        kept.append(item)
    by_run: dict[str, Ended] = {}
    events: set[str] = set()
    for done in sorted(ended, key=lambda e: (e.at, e.event)):
        if done.event in events or done.run in by_run:
            duplicates["pr_ended"] += 1
            continue
        events.add(done.event)
        by_run[done.run] = done
    return Evidence(tuple(kept), by_run, duplicates)
