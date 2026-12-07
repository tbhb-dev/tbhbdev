"""Store complete issue snapshots in SQLite, scoped to a credential's access."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from typing import Protocol
lazy from collections.abc import Iterable
lazy from pathlib import Path

lazy from tbhbdev.content_model import Json

_SCHEMA = """
CREATE TABLE IF NOT EXISTS issues (
    scope TEXT NOT NULL, repo TEXT NOT NULL, number INTEGER NOT NULL,
    body TEXT NOT NULL, PRIMARY KEY (scope, repo, number));
CREATE TABLE IF NOT EXISTS work_items (
    scope TEXT NOT NULL, repo TEXT NOT NULL, issue INTEGER NOT NULL,
    number INTEGER NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY (scope, repo, issue, number));
"""


class Source(Protocol):
    """Numbered pages of issues per repository and Work items per issue.

    A page past the last one is empty.
    """

    def issues(self, repo: str, page: int) -> list[Json]: ...
    def work_items(self, repo: str, issue: int, page: int) -> list[Json]: ...


@dataclass(frozen=True)
class Change:
    """A delivery that arrived during bootstrap: the issue now, or None if gone."""

    repo: str
    number: int
    issue: Json | None


def scope_key(credential: str, access: Iterable[str]) -> str:
    """Name the rows one credential may see, so another access set never shares them."""
    names = "\0".join(sorted(set(access)))
    return sha256(f"{credential}\0{names}".encode()).hexdigest()


def _pages(fetch: Source, repo: str, issue: int | None = None) -> list[Json]:
    found: list[Json] = []
    page = 1
    while True:
        batch = (
            fetch.issues(repo, page)
            if issue is None
            else fetch.work_items(repo, issue, page)
        )
        if not batch:
            return found
        found += batch
        page += 1


class Snapshot:
    """Rows for one scope, published whole or not at all."""

    def __init__(self, path: Path, scope: str) -> None:
        self._path = path
        self._scope = scope
        with closing(sqlite3.connect(path)) as db:
            db.executescript(_SCHEMA)

    def issues(self, repo: str) -> dict[int, Json]:
        """Return the published issues of repo by number."""
        with closing(sqlite3.connect(self._path)) as db:
            rows = db.execute(
                "SELECT number, body FROM issues WHERE scope = ? AND repo = ?",
                (self._scope, repo),
            ).fetchall()
        return {number: json.loads(body) for number, body in rows}

    def work_items(self, repo: str, issue: int) -> list[Json]:
        """Return the published Work items of one issue in number order."""
        with closing(sqlite3.connect(self._path)) as db:
            rows = db.execute(
                "SELECT body FROM work_items WHERE scope = ? AND repo = ?"
                " AND issue = ? ORDER BY number",
                (self._scope, repo, issue),
            ).fetchall()
        return [json.loads(body) for (body,) in rows]

    def bootstrap(
        self, source: Source, repos: Iterable[str], buffered: list[Change]
    ) -> None:
        """Page every repo, replay buffered changes, then publish in one transaction.

        The delivery handler appends to buffered from before the first page, so a
        change made while paging is replayed over the page that may predate it. A
        failing page, nested or not, raises before anything is written.
        """
        states: dict[tuple[str, int], Json] = {}
        items: dict[tuple[str, int], list[Json]] = {}
        for repo in repos:
            for issue in _pages(source, repo):
                number = int(str(issue["number"]))
                states[repo, number] = issue
                items[repo, number] = _pages(source, repo, number)
        for change in buffered:
            key = (change.repo, change.number)
            if change.issue is None:
                states.pop(key, None)
                items.pop(key, None)
            else:
                states[key] = change.issue
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute("DELETE FROM issues WHERE scope = ?", (self._scope,))
            db.execute("DELETE FROM work_items WHERE scope = ?", (self._scope,))
            db.executemany(
                "INSERT INTO issues VALUES (?, ?, ?, ?)",
                [
                    (self._scope, repo, number, json.dumps(issue))
                    for (repo, number), issue in states.items()
                ],
            )
            db.executemany(
                "INSERT INTO work_items VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        self._scope,
                        repo,
                        number,
                        int(str(item["number"])),
                        json.dumps(item),
                    )
                    for (repo, number), group in items.items()
                    for item in group
                ],
            )
