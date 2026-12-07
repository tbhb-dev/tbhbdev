"""Execute snapshot-backed issue view and list commands."""

import os
import re
import sqlite3
from collections import deque
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast

from tbhbdev.adr_decision import DECISION_TYPE, operator_basis
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content.issue_journal import IssueJournal
from tbhbdev.content.issue_snapshot import IssueSnapshotStore, SnapshotScope
from tbhbdev.content_decision_record import LINK_INVERSES, DecisionRecord
from tbhbdev.content_model import Refused, split_issue_record

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Mapping, Sequence

    from tbhbdev.content_model import Json


_PRECEDENT_LIMIT = 10


class SnapshotReadOps(NamedTuple):
    """Callbacks shared with live issue reads."""

    resolve_repos: Callable[[Sequence[str], IssueRef | str | None], list[str]]
    validate_repo: Callable[[str], str]
    resolve_reference: Callable[[list[Json], str], list[Json]]
    view_issue: Callable[[list[Json], list[str], IssueRef | str], Json | None]
    matches: Callable[[Json, Mapping[str, str]], bool]
    emit: Callable[
        [argparse.Namespace, Json, list[Json], Sequence[str], list[str]], int
    ]


def _snapshot_repos(
    args: argparse.Namespace,
    ref: IssueRef | str | None,
    ops: SnapshotReadOps,
) -> list[str]:
    if isinstance(ref, IssueRef) and not args.repo:
        return [ops.validate_repo(f"{ref.owner}/{ref.repo}")]
    return ops.resolve_repos(args.repo or [], ref)


def _snapshot_view(
    rows: list[Json], ref: IssueRef | str, ops: SnapshotReadOps
) -> tuple[list[Json], Json | None]:
    matched = (
        [
            row
            for row in rows
            if str(row.get("address", "")).casefold() == ref.issue_id.casefold()
        ]
        if isinstance(ref, IssueRef)
        else ops.resolve_reference(rows, ref)
    )
    return matched, ops.view_issue(matched, [], ref)


def _snapshot_list(
    args: argparse.Namespace,
    store: IssueSnapshotStore,
    rows: list[Json],
    filters: Mapping[str, str],
    ops: SnapshotReadOps,
) -> tuple[list[Json], int | str | None]:
    cursor_val = getattr(args, "cursor", 0)
    if isinstance(cursor_val, str) or (
        args.limit is not None and not filters and cursor_val == 0
    ):
        reader = os.environ.get("TBHBDEV_SNAPSHOT_READER") or "default"
        limit = args.limit or max(len(rows), 1)
        cursor_arg = cursor_val if isinstance(cursor_val, str) else None
        return store.page("issue", reader, limit=limit, cursor=cursor_arg)
    filtered = [row for row in rows if ops.matches(row, filters)] if filters else rows
    offset = cast("int", cursor_val)
    end = offset + args.limit if args.limit is not None else len(filtered)
    return filtered[offset:end], end if end < len(filtered) else None


def snapshot_store(repos: Sequence[str]) -> IssueSnapshotStore:
    """Open the issue snapshot for the configured credential and repositories."""
    db_path = Path(
        os.environ.get("TBHBDEV_ISSUE_SNAPSHOT") or ".tbhbdev/issue-snapshot.sqlite3"
    )
    credential = os.environ.get("TBHBDEV_SNAPSHOT_CREDENTIAL") or "default"
    return IssueSnapshotStore(db_path, SnapshotScope(credential, tuple(repos)))


def run_snapshot_read(
    args: argparse.Namespace,
    filters: Mapping[str, str],
    ref: IssueRef | str | None,
    ops: SnapshotReadOps,
) -> int:
    """Serve issue view or list from the local snapshot store."""
    sections = args.include or []
    repos = _snapshot_repos(args, ref, ops)
    store = snapshot_store(repos)
    rows = store.run_snapshot(offline=True).rows["issue"]
    repo_set = {repo.casefold() for repo in repos}
    rows = [row for row in rows if str(row.get("repo", "")).casefold() in repo_set]
    result: Json = {"schema_version": 1, "complete": True, "problems": []}
    if ref is not None:
        matched, issue = _snapshot_view(rows, ref, ops)
        result["issue"] = issue
        return ops.emit(args, result, matched, sections, [])
    page, next_cursor = _snapshot_list(args, store, rows, filters, ops)
    result.update(issues=page, next_cursor=next_cursor)
    return ops.emit(args, result, page, sections, [])


@dataclass(frozen=True)
class _Ruling:
    issue: Json
    record: DecisionRecord | None
    scope: frozenset[str]
    text: str
    day: date
    pending: bool

    @property
    def id(self) -> str:
        return self.record.id if self.record else str(self.issue["address"])


def _ruling(issue: Json, journal: Path) -> _Ruling | None:
    body = str(issue["body"])
    values: Json = {}
    with suppress(ValueError, Refused):
        body, parsed = split_issue_record(body)
        values = parsed or {}
    if (issue.get("type") or values.get("type")) != DECISION_TYPE:
        return None
    record = None
    with suppress(Refused):
        record = DecisionRecord.from_dict(values)
    raw_scope = values.get("scope")
    items = cast("list[object]", raw_scope) if isinstance(raw_scope, list) else []
    scope = frozenset(
        item.strip().casefold() for item in items if isinstance(item, str)
    )
    day = datetime.fromisoformat(record.dates.decided).date() if record else date.max
    pending = IssueJournal.has_pending_steps(journal, str(issue["address"]))
    return _Ruling(issue, record, scope, body, day, pending)


def _search(rulings: dict[str, _Ruling], query: str) -> list[str]:
    terms = re.findall(r"[^\W_]+", query)
    if not terms:
        return []
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("CREATE VIRTUAL TABLE rulings USING fts5(id UNINDEXED, body)")
        rows = [
            (key, f"{row.issue['title']}\n{row.text}") for key, row in rulings.items()
        ]
        conn.executemany("INSERT INTO rulings VALUES (?, ?)", rows)
        match = " ".join(f'"{term}"' for term in terms)
        hits = conn.execute(
            "SELECT id FROM rulings WHERE rulings MATCH ? ORDER BY rank, id", (match,)
        )
        return [key for (key,) in hits]


class _DecisionIndex:
    def __init__(self, rows: list[Json], at: date, journal: Path) -> None:
        self.at = at
        self.rulings = {
            ruling.id: ruling for row in rows if (ruling := _ruling(row, journal))
        }
        self.visible = {f"issue:{row['address']}" for row in rows} | self.rulings.keys()
        self.links = {
            key: ruling.record.links.to_dict() if ruling.record else {}
            for key, ruling in self.rulings.items()
        }
        for key, links in self.links.items():
            for forward, inverse in LINK_INVERSES.items():
                for source, target in ((forward, inverse), (inverse, forward)):
                    for endpoint in links.get(source, []):
                        reverse = self.links.get(endpoint, {}).get(target)
                        if reverse is not None and key not in reverse:
                            reverse.append(key)

    def changes(self, key: str, link: str) -> list[str]:
        return [
            endpoint
            for endpoint in self.links[key].get(link, [])
            if (other := self.rulings.get(endpoint))
            and other.day <= self.at
            and other.record
            and other.record.status not in {"proposed", "rejected"}
        ]

    def validity(self, ruling: _Ruling) -> str:
        record = ruling.record
        if not record or ruling.pending:
            return "unknown"
        if ruling.day > self.at:
            return "future"
        links = self.links[ruling.id]
        endpoints = {endpoint for targets in links.values() for endpoint in targets}
        if not endpoints <= self.visible or any(
            other.pending and other.day <= self.at
            for endpoint in endpoints
            if (other := self.rulings.get(endpoint))
        ):
            return "unknown"
        for status, link in (
            ("superseded", "superseded_by"),
            ("amended", "amended_by"),
        ):
            if self.changes(ruling.id, link):
                return status
            if record.status == status and not links[link]:
                return "unknown"
        active = {"decided", "active", "amended", "superseded"}
        return "valid" if record.status in active else "inactive"

    def describe(self, key: str, *, history: bool) -> Json:
        ruling = self.rulings[key]
        record = ruling.record
        validity = self.validity(ruling)
        result: Json = {
            **(record.private_receipt() if record else {}),
            **{name: ruling.issue[name] for name in ("address", "title", "state")},
            "id": key,
            "validity": validity,
            "authority": "operator"
            if (
                record
                and validity in {"valid", "amended", "superseded"}
                and operator_basis(ruling.issue, record.basis, key, self.at)
            )
            else "unknown",
            "scope": sorted(ruling.scope),
            "links": {
                kind: sorted(set(endpoints) & self.visible)
                for kind, endpoints in self.links[key].items()
            },
        }
        if history:
            result["history"] = {
                endpoint: other.record.dates.to_dict()
                for endpoints in self.links[key].values()
                for endpoint in endpoints
                if (other := self.rulings.get(endpoint)) and other.record
            }
        return result

    def precedent(self, keys: list[str], scope: set[str]) -> list[str]:
        def overlaps(key: str) -> bool:
            candidate = self.rulings[key].scope
            return not scope or not candidate or not scope.isdisjoint(candidate)

        queue = deque(filter(overlaps, keys))
        seen: set[str] = set()
        results: list[str] = []
        while queue and len(results) < _PRECEDENT_LIMIT:
            key = queue.popleft()
            if key in seen:
                continue
            seen.add(key)
            validity = self.validity(self.rulings[key])
            if validity == "superseded":
                queue.extend(self.changes(key, "superseded_by"))
            elif validity in {"valid", "amended", "unknown"}:
                if overlaps(key):
                    results.append(key)
                if validity == "amended":
                    queue.extend(self.changes(key, "amended_by"))
        return results


def read_decisions(
    rows: list[Json], args: argparse.Namespace, journal: Path
) -> list[Json]:
    """Find and describe the visible decisions in one authorized snapshot."""
    index = _DecisionIndex(rows, args.at, journal)
    keys = _search(index.rulings, args.query) if args.query else list(index.rulings)
    if args.ref:
        ref = args.ref.casefold()
        keys = [
            key
            for key in keys
            if ref == key.casefold() or ref == index.rulings[key].issue["address"]
        ]
    if args.read == "precedent":
        keys = index.precedent(keys, {value.strip().casefold() for value in args.scope})
    return [index.describe(key, history=args.history) for key in keys]
