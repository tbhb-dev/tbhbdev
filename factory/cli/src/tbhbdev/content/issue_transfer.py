"""Preflight a GitHub issue transfer."""

import argparse
import json
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue_read import (
    _CONNECTION,
    _REPOSITORY,
    _at,
    _GitHubReader,
    qualified_ref,
)
from tbhbdev.content.issues import check_text
from tbhbdev.content_model import Refused
lazy from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from collections.abc import Callable

    from tbhbdev.content.issue_client import IssueRef
    from tbhbdev.content_model import Json


def add_flags(parser: argparse.ArgumentParser, non_blank: Callable[[str], str]) -> None:
    """Register arguments for a dry-run transfer."""
    parser.add_argument("id", type=non_blank, metavar="OWNER/REPO#N")
    parser.add_argument("--repo", required=True, metavar="OWNER/REPO")
    parser.add_argument("--dry-run", action="store_true", required=True)


def run(args: argparse.Namespace) -> str:
    """Render the transfer preflight result."""
    return json.dumps(_preflight(args.id, args.repo))


def _transfer_audience(reader: _GitHubReader, repo: str) -> tuple[str, set[object]]:
    metadata = reader.api.rest("GET", f"/repos/{repo}")
    visibility = str(metadata.get("visibility")).upper()
    if (
        str(metadata.get("full_name")).casefold() != repo
        or _at(metadata, "owner", "type") != "Organization"
        or visibility not in {"PUBLIC", "INTERNAL", "PRIVATE"}
    ):
        msg = f"cannot confirm organization repository and visibility for {repo}"
        raise Refused(msg)
    if visibility == "PUBLIC":
        return visibility, set()
    owner, name = repo.split("/")
    query = _REPOSITORY % ("$cursor: String", _CONNECTION % ("collaborators", "", "id"))
    rows = reader.pages(query, {"owner": owner, "name": name}, "repository", repo)
    if reader.problems or any(not isinstance(row.get("id"), str) for row in rows):
        msg = f"cannot verify repository audience for {repo}"
        raise Refused(msg)
    return visibility, {row["id"] for row in rows}


def _preflight(address: str, destination: str) -> dict[str, object]:
    ref = qualified_ref(address.casefold())
    if ref is None:
        msg = "expected a qualified address of the form owner/repo#N"
        raise argparse.ArgumentTypeError(msg)
    source = close.issue_repository(f"{ref.owner}/{ref.repo}")
    target = close.issue_repository(destination).casefold()
    if source == target or ref.owner != target.split("/", 1)[0]:
        msg = "transfer requires a different repository in the same organization"
        raise Refused(msg)
    reader = _GitHubReader()
    source_visibility, source_readers = _transfer_audience(reader, source)
    visibility, readers = _transfer_audience(reader, target)
    if visibility != source_visibility or readers != source_readers:
        msg = "source and destination have incompatible visibility or audiences"
        raise Refused(msg)
    rows = reader.summaries([], ref)
    if not rows or reader.problems:
        msg = "cannot verify the source issue and its ID"
        raise Refused(msg)
    row = rows[0]
    body, milestone = _source_details(reader, ref, source, row["node_id"])
    result = {"old_address": ref.issue_id, "destination": target, "id": row["id"]}
    if row["state"] == "closed":
        return result | {"capability": "closed-unverified"}
    text = _issue_history(reader, row, body, milestone)
    check_text(reader.api, text, "issue history", visibility, repo=target)
    return result | {"capability": "open-preflight-passed"}


def _source_details(
    reader: _GitHubReader, ref: IssueRef, source: str, node_id: object
) -> tuple[str, object]:
    query = """query($id: ID!) { node(id: $id) { ... on Issue {
      number repository { nameWithOwner } body milestone { title description }
    } } }"""
    details = _at(reader.fetch(query, {"id": node_id}), "data", "node")
    if (
        str(_at(details, "repository", "nameWithOwner")).casefold() != source
        or _at(details, "number") != ref.number
        or not isinstance(body := _at(details, "body"), str)
    ):
        msg = "cannot verify that the source address still names the issue"
        raise Refused(msg)
    return body, _at(details, "milestone")


def _issue_history(
    reader: _GitHubReader, row: Json, body: str, milestone: object
) -> str:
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
        for edit in reader.pages(query, {"id": node_id}, "node", "issue history")
    ]
    if reader.problems or any(
        edit.get("deletedAt") or not isinstance(edit.get("diff"), str) for edit in edits
    ):
        msg = "cannot scan incomplete issue history"
        raise Refused(msg)
    fields = cast("dict[str, object]", row["fields"])
    history = [row["title"], body, *fields.values()]
    if isinstance(milestone, dict):
        history.extend(milestone.values())
    for item in (*comments, *labels, *titles, *edits):
        history.extend(item.values())
    return "\n".join(str(value) for value in history if value is not None)
