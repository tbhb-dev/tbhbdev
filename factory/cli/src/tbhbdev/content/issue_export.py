"""Export the issues that changed in a private interval of the writer journal."""

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue_client import GitHubClient, IssueRef, SubprocessError
from tbhbdev.content.issue_journal import IssueJournal
from tbhbdev.content.issue_snapshot import IssueSnapshotStore, SnapshotScope
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from tbhbdev.content.issue_client import Client
    from tbhbdev.content.issue_journal import IssueReceipt
    from tbhbdev.content_model import Json


def _watermark(receipts: list[IssueReceipt]) -> dict[str, int]:
    """Map each journaled issue to the newest revision its receipts record."""
    marks: dict[str, int] = {}
    for receipt in receipts:
        if receipt.issue_id is not None:
            key = receipt.issue_id.casefold()
            marks[key] = max(marks.get(key, 0), receipt.revisions.get("current", 0))
    return marks


def _follow_transfer(api: Client, ref: IssueRef) -> str | None:
    """Return the address the issue moved to, or None when GitHub cannot say."""
    try:
        found = api.rest("GET", ref.path)
    except OSError, RuntimeError, ValueError, SubprocessError:
        return None
    repository = str(found.get("repository_url", "")).rpartition("/repos/")[2]
    number = found.get("number")
    return f"{repository}#{number}".casefold() if repository and number else None


def _entry(row: Json | None, issue_id: str, journal: IssueJournal) -> Json:
    receipts = [
        r for r in journal.receipts() if (r.issue_id or "").casefold() == issue_id
    ]
    entry: Json = {
        "id": issue_id,
        "origin": journal.origin_of(issue_id),
        "revisions": {r.request_id: r.revisions for r in receipts},
        "transitions": [step for r in receipts for step in r.completed_steps],
    }
    if row is not None:
        entry |= {
            "node_id": row["node_id"],
            "address": row["address"],
            "title": row["title"],
            "state": row["state"],
            "fields": row["fields"],
            "labels": row["labels"],
            "notes": row["comments"],
            "edges": row["graph"],
        }
    return entry


def _page_inventory(
    api: Client, store: IssueSnapshotStore, work_project: str | None
) -> tuple[dict[str, Json] | None, list[str], list[str]]:
    """Page the inventory; return its rows by address, Work members and problems."""
    try:
        store.bootstrap(api, work_project=work_project)
        rows = {str(r["address"]): r for r in store.list_rows("issue")}
        items = store.list_rows("work_item")
    except Refused as exc:
        return None, [], [f"inventory not fully paged: {exc}"]
    members = sorted(str(r["issue_address"]) for r in items if r.get("issue_address"))
    return rows, members, []


def _find_row(
    api: Client, issue_id: str, rows: dict[str, Json], problems: list[str]
) -> Json | None:
    """Find the inventory row for an issue, following a transfer if it moved."""
    if row := rows.get(issue_id):
        return row
    owner_repo, _, number = issue_id.partition("#")
    owner, _, repo = owner_repo.partition("/")
    target = _follow_transfer(api, IssueRef(owner, repo, int(number)))
    if target and target != issue_id:
        if row := rows.get(target):
            return row
        problems.append(f"{issue_id} moved to {target}, which is not accessible")
    else:
        problems.append(f"{issue_id} is missing from the inventory without a transfer")
    return None


def export_changes(
    api: Client,
    store: IssueSnapshotStore,
    journal: IssueJournal,
    *,
    since: Json,
    work_project: str | None = None,
) -> Json:
    """Export issues whose journal revision passed ``since`` by the end of paging.

    W0 is read before the inventory is paged and W1 after it. The result is
    incomplete when a page is missing, a moved issue cannot be reached, an
    issue vanished without a transfer, or the journal advanced mid-export.
    """
    w0 = _watermark(journal.receipts())
    rows, members, problems = _page_inventory(api, store, work_project)
    receipts = journal.receipts()
    w1 = _watermark(receipts)
    if w0 != w1:
        problems.append("the journal advanced while the inventory was paged")
    problems += [
        f"request {r.request_id} has no issue yet"
        for r in receipts
        if r.issue_id is None
    ]
    seen = cast("dict[str, int]", since.get("w1", {}))
    entries = [
        _entry(
            _find_row(api, issue_id, rows, problems) if rows is not None else None,
            issue_id,
            journal,
        )
        for issue_id, revision in sorted(w1.items())
        if revision > seen.get(issue_id, 0)
    ]
    before = set(cast("list[str]", since.get("work_members", [])))
    return {
        "schema_version": 1,
        "complete": not problems,
        "problems": problems,
        "w0": w0,
        "w1": w1,
        "work_members": members,
        "removed_work_members": sorted(before - set(members)) if work_project else [],
        "issues": entries,
    }


def add_flags(add: Callable[..., argparse.ArgumentParser]) -> None:
    """Add the export verb to the issue command."""
    export = add("export", help="Export issues changed in the journal.")
    export.add_argument("--repo", action="append", required=True, metavar="OWNER/REPO")
    export.add_argument("--since", type=Path, help="A previous export to continue.")
    export.add_argument("--work-project", help="Work project node ID.")


def run(args: argparse.Namespace) -> int:
    """Print the export and return 1 when it is incomplete."""
    since = json.loads(args.since.read_text(encoding="utf-8")) if args.since else {}
    credential = os.environ.get("TBHBDEV_SNAPSHOT_CREDENTIAL") or "default"
    cache = (
        os.environ.get("TBHBDEV_ISSUE_SNAPSHOT") or ".tbhbdev/issue-snapshot.sqlite3"
    )
    scope = SnapshotScope(credential, tuple(args.repo))
    result = export_changes(
        GitHubClient(),
        IssueSnapshotStore(cache, scope),
        IssueJournal(),
        since=since,
        work_project=args.work_project,
    )
    print(json.dumps(result, indent=2))
    return 0 if result["complete"] else 1
