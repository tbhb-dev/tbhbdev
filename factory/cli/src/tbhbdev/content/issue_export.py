"""Export the issues that changed in a private interval of the writer journal."""

from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue_client import IssueRef, SubprocessError
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from tbhbdev.content.issue_client import Client
    from tbhbdev.content.issue_journal import IssueJournal, IssueReceipt
    from tbhbdev.content.issue_snapshot import IssueSnapshotStore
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
    problems: list[str] = []
    rows: dict[str, Json] | None = None
    members: list[str] = []
    try:
        store.bootstrap(api, work_project=work_project)
        rows = {str(r["address"]): r for r in store.list_rows("issue")}
        members = sorted(
            str(r["issue_address"])
            for r in store.list_rows("work_item")
            if r.get("issue_address")
        )
    except Refused as exc:
        problems.append(f"inventory not fully paged: {exc}")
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
    entries: list[Json] = []
    for issue_id, revision in sorted(w1.items()):
        if revision <= seen.get(issue_id, 0):
            continue
        row = rows.get(issue_id) if rows is not None else None
        if rows is not None and row is None:
            owner_repo, _, number = issue_id.partition("#")
            owner, _, repo = owner_repo.partition("/")
            target = _follow_transfer(api, IssueRef(owner, repo, int(number)))
            row = rows.get(target) if target else None
            if row is None:
                problems.append(
                    f"{issue_id} moved to {target}, which is not accessible"
                    if target and target != issue_id
                    else f"{issue_id} is missing from the inventory without a transfer"
                )
        entries.append(_entry(row, issue_id, journal))
    removed = sorted(
        set(cast("list[str]", since.get("work_members", []))) - set(members)
    )
    return {
        "schema_version": 1,
        "complete": not problems,
        "problems": problems,
        "w0": w0,
        "w1": w1,
        "work_members": members,
        "removed_work_members": removed if work_project else [],
        "issues": entries,
    }
