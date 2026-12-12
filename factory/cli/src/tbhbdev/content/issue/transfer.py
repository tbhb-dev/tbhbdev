"""Preflight checks for moving a GitHub issue to another repository."""

import argparse
import json
from functools import partial
from typing import cast
lazy from collections.abc import Callable

from tbhbdev.content import issues as content
from tbhbdev.content.issue import read as issue_read
from tbhbdev.content.issue.live_query import _CONNECTION, _REPOSITORY, at
from tbhbdev.content.issue.read import _GitHubReader
from tbhbdev.content.issue.read_snapshot import issue_repository
lazy from tbhbdev.support.json import JSON


def add_flags(
    add: Callable[..., argparse.ArgumentParser],
    listing: argparse.ArgumentParser,
    view: argparse.ArgumentParser,
    text: Callable[[str], str],
) -> None:
    """Add the live read flags and the move verb to the issue command."""
    issue_read.add_live_read_flags(listing, view, text)
    move = add("move", help="Check a proposed GitHub issue transfer.")
    move.add_argument("id", type=text, metavar="OWNER/REPO#N")
    move.add_argument("--repo", required=True, metavar="OWNER/REPO")
    move.add_argument("--dry-run", action="store_true", required=True)


def run_if_requested(args: argparse.Namespace) -> int | None:
    """Run the move verb, or defer to the live read verbs."""
    if args.verb != "move":
        return issue_read.run_if_requested(args)
    print(_run_move(args.id, args.repo))
    return 0


def _audience(reader: _GitHubReader, repo: str) -> tuple[str, set[object]]:
    metadata = reader.api.rest("GET", f"/repos/{repo}")
    visibility = str(metadata.get("visibility")).upper()
    if (
        str(metadata.get("full_name")).casefold() != repo
        or at(metadata, "owner", "type") != "Organization"
        or visibility not in {"PUBLIC", "INTERNAL", "PRIVATE"}
    ):
        msg = f"cannot confirm organization repository and visibility for {repo}"
        raise content.Refused(msg)
    if visibility == "PUBLIC":
        return visibility, set()
    owner, name = repo.split("/")
    query = _REPOSITORY % ("$cursor: String", _CONNECTION % ("collaborators", "", "id"))
    rows = reader.pages(
        partial(reader.page, query, {"owner": owner, "name": name}, "repository"), repo
    )
    if reader.problems or any(not isinstance(row.get("id"), str) for row in rows):
        msg = f"cannot verify repository audience for {repo}"
        raise content.Refused(msg)
    return visibility, {row["id"] for row in rows}


def _run_move(address: str, repository: str) -> str:
    """Check a proposed issue transfer and return its JSON result."""
    ref = issue_read.qualified_ref(address.casefold())
    if ref is None:
        msg = "expected a qualified address of the form owner/repo#N"
        raise argparse.ArgumentTypeError(msg)
    source = issue_repository(f"{ref.owner}/{ref.repo}")
    target = issue_repository(repository).casefold()
    if source == target or ref.owner != target.split("/", 1)[0]:
        msg = "transfer requires a different repository in the same organization"
        raise content.Refused(msg)
    reader = _GitHubReader()
    source_visibility, source_readers = _audience(reader, source)
    visibility, readers = _audience(reader, target)
    if visibility != source_visibility or readers != source_readers:
        msg = "source and destination have incompatible visibility or audiences"
        raise content.Refused(msg)
    rows = reader.qualified(ref)
    if reader.problems:
        msg = "cannot verify the source issue and its ID"
        raise content.Refused(msg)
    row = rows[0]
    query = """query($id: ID!) { node(id: $id) { ... on Issue {
      number repository { nameWithOwner } body milestone { title description }
    } } }"""
    details = at(reader.fetch(query, {"id": row["node_id"]}), "data", "node")
    if (
        str(at(details, "repository", "nameWithOwner")).casefold() != source
        or at(details, "number") != ref.number
        or not isinstance(body := at(details, "body"), str)
    ):
        msg = "cannot verify that the source address still names the issue"
        raise content.Refused(msg)
    result = {"old_address": ref.issue_id, "destination": target, "id": row["id"]}
    if row["state"] == "closed":
        return json.dumps(result | {"capability": "closed-unverified"})

    text = _history(reader, row, body, at(details, "milestone"))
    content.check_text(reader.api, text, "issue history", visibility, repo=target)
    return json.dumps(result | {"capability": "open-preflight-passed"})


def _history(reader: _GitHubReader, row: JSON, body: str, milestone: object) -> str:
    comments = reader.related(row, "comments", "id body")
    labels = reader.related(row, "labels", "name description")
    titles = reader.related(
        row,
        "timelineItems",
        "... on RenamedTitleEvent { previousTitle currentTitle }",
        options=", itemTypes: [RENAMED_TITLE_EVENT]",
    )
    connection = _CONNECTION % ("userContentEdits", "", "diff deletedAt")
    query = (
        "query($id: ID!, $cursor: String) { node(id: $id) {"
        f" ... on Issue {{ {connection} }} ... on IssueComment {{ {connection} }} }} }}"
    )
    edits = [
        edit
        for node_id in (row["node_id"], *(comment["id"] for comment in comments))
        for edit in reader.pages(
            partial(reader.page, query, {"id": node_id}, "node"), "issue history"
        )
    ]
    if reader.problems or any(
        edit.get("deletedAt") or not isinstance(edit.get("diff"), str) for edit in edits
    ):
        msg = "cannot scan incomplete issue history"
        raise content.Refused(msg)
    fields = cast("JSON", row["fields"])
    history = [row["title"], body, *fields.values()]
    if isinstance(milestone, dict):
        history.extend(milestone.values())
    for item in (*comments, *labels, *titles, *edits):
        history.extend(item.values())
    return "\n".join(str(value) for value in history if value is not None)
