"""Export changed issues between writer journal watermarks."""

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from tbhbdev.content import issues as content
from tbhbdev.content.issue_client import GitHubClient, SubprocessError
from tbhbdev.content.issue_journal import IssueJournal
from tbhbdev.content.issue_read import (
    _CONNECTION,
    _ISSUE_FIELDS,
    _REPOSITORY,
    _at,
    _GitHubReader,
    _repositories,
    qualified_ref,
)
from tbhbdev.userconfig import ConfigError

if TYPE_CHECKING:
    from tbhbdev.content_model import Json

_TRANSFER_QUERY = _REPOSITORY % (
    "$number: Int!",
    f"issue(number: $number) {{ repository {{ nameWithOwner }} {_ISSUE_FIELDS} }}",
)
_WORK_ITEMS_QUERY = (
    "query($project: ID!, $cursor: String) { node(id: $project) { ... on ProjectV2 { "
    + _CONNECTION
    % (
        "items",
        "",
        "id content { ... on Issue { number repository { nameWithOwner } } }",
    )
    + " } } }"
)
_TIMELINE_FIELDS = (
    "__typename createdAt ... on TransferredEvent { fromRepository { nameWithOwner } }"
)


def _non_blank(raw: str) -> str:
    if not raw.strip():
        msg = "blank"
        raise argparse.ArgumentTypeError(msg)
    return raw


def main(argv: list[str], prog: str) -> int:
    """Run the `tbhbdev issue export` command."""
    parser = argparse.ArgumentParser(
        prog=f"{prog} export", description="Export changed issues between watermarks."
    )
    parser.add_argument("--repo", action="append", metavar="OWNER/REPO")
    parser.add_argument("--work-project", type=_non_blank, metavar="PROJECT_ID")
    parser.add_argument("--json", action="store_true")
    try:
        args = parser.parse_args(argv)
        repos = _repositories(args.repo or [], None)
        result = export_issues(repos, work_project=args.work_project)
    except (content.Refused, ConfigError, argparse.ArgumentTypeError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1 if isinstance(exc, content.Refused) else 64
    except (OSError, RuntimeError, TypeError, ValueError, SubprocessError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result))
    else:
        for item in cast("list[Json]", result["issues"]):
            print(
                f"{item.get('id') or '-'}\t{item['address']}\t"
                f"{item['state']}\t{item.get('origin') or '-'}\t{item['title']}"
            )
        sys.stderr.writelines(f"{p}\n" for p in cast("list[str]", result["problems"]))
    return 2 if result["problems"] else 0


def _work_members(reader: _GitHubReader, project_id: str | None) -> set[str] | None:
    if not project_id:
        return None
    items = reader.pages(
        _WORK_ITEMS_QUERY, {"project": project_id}, "node", f"Work project {project_id}"
    )
    members: set[str] = set()
    for item in items:
        owner_repo = _at(item, "content", "repository", "nameWithOwner")
        number = _at(item, "content", "number")
        if isinstance(owner_repo, str) and type(number) is int:
            members.add(f"{owner_repo.casefold()}#{number}")
    return members


def _follow_transfer(
    reader: _GitHubReader, address: str, by_address: dict[str, Json]
) -> str | None:
    ref = qualified_ref(address)
    if ref is None:
        reader.problems.append(f"{address}: unexplained removal")
        return None
    resp = reader.fetch(
        _TRANSFER_QUERY, {"owner": ref.owner, "name": ref.repo, "number": ref.number}
    )
    node = _at(resp, "data", "repository", "issue")
    repo_name = _at(node, "repository", "nameWithOwner")
    number = node.get("number") if isinstance(node, dict) else None
    if (
        not isinstance(node, dict)
        or not isinstance(repo_name, str)
        or type(number) is not int
    ):
        reader.problems.append(
            f"{address}: inaccessible transfer or unexplained removal"
        )
        return None
    target_repo = repo_name.casefold()
    new_addr = f"{target_repo}#{number}"
    if new_addr not in by_address:
        by_address[new_addr] = reader.summary(node, target_repo)
    return new_addr


def _transitions(
    reader: _GitHubReader, row: Json, receipts: list[Json]
) -> tuple[list[Json], str | None, bool]:
    timeline = reader.related(row, "timelineItems", _TIMELINE_FIELDS)
    events: list[Json] = []
    transferred_from: str | None = None
    removed_from_work = False
    for entry in timeline:
        name = entry.get("__typename")
        event: Json = {"source": "github", "event": name, "at": entry.get("createdAt")}
        if name == "TransferredEvent" and isinstance(
            src := _at(entry, "fromRepository", "nameWithOwner"), str
        ):
            event["from_repository"] = src.casefold()
            transferred_from = transferred_from or src.casefold()
        if name == "RemovedFromProjectV2Event":
            removed_from_work = True
        events.append(event)
    events.extend(
        {
            "source": "journal",
            "request_id": rec["request_id"],
            "steps": rec["completed_steps"],
            "watermark": rec.get("watermark", 0),
        }
        for rec in receipts
    )
    return events, transferred_from, removed_from_work


@dataclass(frozen=True)
class _JournalIndex:
    journal: IssueJournal
    w0: int
    w1: int
    by_issue: dict[str, list[Json]]
    states: dict[str, Json]


def _load_journal(journal: IssueJournal) -> _JournalIndex:
    root = journal.root
    wm_path = root / "watermarks.json"
    wm = (
        cast("dict[str, int]", json.loads(wm_path.read_text("utf-8")))
        if wm_path.is_file()
        else {}
    )
    by_issue: dict[str, list[Json]] = defaultdict(list)
    for path in sorted(root.glob("req-*.json")):
        rec = cast("Json", json.loads(path.read_text("utf-8")))
        if rec.get("status") == "completed" and isinstance(
            iid := rec.get("issue_id"), str
        ):
            by_issue[iid.casefold()].append(rec)
    states: dict[str, Json] = {}
    for path in sorted(root.glob("issue-*.json")):
        state = cast("Json", json.loads(path.read_text("utf-8")))
        if isinstance(iid := state.get("issue_id"), str):
            states[iid.casefold()] = state
    return _JournalIndex(
        journal,
        wm.get("freeze", 0),
        wm.get("final", wm.get("seq", 0)),
        by_issue,
        states,
    )


def _export_row(
    reader: _GitHubReader,
    row: Json,
    index: _JournalIndex,
    origin_alias: dict[str, str],
    work_members: set[str] | None,
) -> Json | None:
    addr = str(row["address"]).casefold()
    orig = origin_alias.get(addr, addr)
    state = index.states.get(orig) or index.states.get(addr) or {}
    recs = index.by_issue.get(orig, []) + (
        index.by_issue.get(addr, []) if orig != addr else []
    )
    wm = cast("int", state.get("watermark", 0))
    window = [
        r
        for r in recs
        if index.w0 == 0 or index.w0 < cast("int", r.get("watermark", 0)) <= index.w1
    ]
    if not (
        index.w0 == 0
        or (index.w0 < wm <= index.w1)
        or window
        or addr in origin_alias
        or not state
    ):
        return None
    row["notes"] = reader.related(row, "comments", "id body updatedAt")
    row["edges"] = reader.relations(row)
    transitions, tl_from, tl_removed = _transitions(reader, row, window)
    origin = (
        index.journal.origin_of(orig)
        or index.journal.origin_of(addr)
        or next(
            (
                rec_orig
                for r in reversed(recs)
                if isinstance(rec_orig := r.get("origin"), str)
            ),
            None,
        )
    )
    in_work = (
        addr in work_members
        if work_members is not None
        else bool(cast("dict[str, object]", row["fields"]).get("Work status"))
    )
    had_work = any(
        "add_to_project" in cast("list[str]", r["completed_steps"]) for r in recs
    )
    return {
        "id": row["id"],
        "node_id": row["node_id"],
        "address": row["address"],
        "repo": row["repo"],
        "title": row["title"],
        "state": row["state"],
        "type": row["type"],
        "origin": origin,
        "revisions": {
            **cast("dict[str, object]", row["revisions"]),
            "journal_revision": state.get("revision"),
            "watermark": wm or None,
            "receipts": [
                {
                    "request_id": r["request_id"],
                    "status": r["status"],
                    "revisions": r["revisions"],
                    "watermark": r.get("watermark", 0),
                }
                for r in window
            ],
        },
        "fields": row["fields"],
        "notes": row["notes"],
        "transitions": transitions,
        "edges": row["edges"],
        "transferred_from": origin_alias.get(addr) or tl_from,
        "work_member": in_work,
        "work_removed": tl_removed
        or (work_members is not None and had_work and not in_work),
    }


def export_issues(
    repos: list[str], *, work_project: str | None = None
) -> dict[str, object]:
    """Export changed issues between journal watermarks W0 and W1."""
    index = _load_journal(IssueJournal())
    reader = _GitHubReader()
    reader.api = GitHubClient()
    by_address: dict[str, Json] = {
        str(r["address"]).casefold(): r for r in reader.summaries(repos, None)
    }
    work_members = _work_members(reader, work_project)

    origin_alias: dict[str, str] = {}
    known_ids = set(index.states) | {
        k
        for k, rs in index.by_issue.items()
        if any(cast("int", r.get("watermark", 0)) <= index.w1 for r in rs)
    }
    for known in sorted(known_ids):
        if known not in by_address and (
            new_addr := _follow_transfer(reader, known, by_address)
        ):
            origin_alias[new_addr] = known

    exported = [
        item
        for row in by_address.values()
        if (item := _export_row(reader, row, index, origin_alias, work_members))
    ]
    exported.sort(key=lambda r: (r["id"] is None, str(r["id"]), str(r["address"])))
    return {
        "schema_version": 1,
        "complete": not reader.problems,
        "problems": reader.problems,
        "watermarks": {"w0": index.w0, "w1": index.w1},
        "issues": exported,
    }
