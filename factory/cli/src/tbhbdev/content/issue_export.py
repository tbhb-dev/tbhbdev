"""Export every issue in the authorized inventory with its private origin."""

import json
from typing import TYPE_CHECKING
lazy import argparse
lazy from collections.abc import Callable

from tbhbdev.content import issue_transfer
from tbhbdev.content.issue_journal import IssueJournal
from tbhbdev.content.issue_read import _GitHubReader

if TYPE_CHECKING:
    from tbhbdev.content.issue_journal import IssueReceipt
    from tbhbdev.content_model import Json

_TRANSITIONS = (
    "__typename ... on ClosedEvent { createdAt } ... on ReopenedEvent { createdAt }"
)
_TRANSITION_TYPES = ", itemTypes: [CLOSED_EVENT, REOPENED_EVENT]"


def add_flags(
    add: Callable[..., argparse.ArgumentParser],
    listing: argparse.ArgumentParser,
    view: argparse.ArgumentParser,
    text: Callable[[str], str],
) -> None:
    """Add the export verb and the verbs the transfer module adds."""
    issue_transfer.add_flags(add, listing, view, text)
    export = add("export", help="Export issues with their private journal origin.")
    export.add_argument("--repo", action="append", required=True, metavar="OWNER/REPO")


def run_if_requested(args: argparse.Namespace) -> int | None:
    """Run the export verb, or defer to the transfer module's verbs."""
    if args.verb != "export":
        return issue_transfer.run_if_requested(args)
    output, status = _run(args)
    print(output)
    return status


def _run(args: argparse.Namespace) -> tuple[str, int]:
    journal = IssueJournal()
    start = journal.watermark()
    reader = _GitHubReader()
    issues = [_export(reader, row) for row in reader.summaries(args.repo, None)]
    end = journal.watermark()
    receipts = [r for r in journal.receipts() if r.issue_id]
    removed = _removed_issues(args.repo, issues, receipts)
    for issue in issues:
        mine = [r for r in receipts if str(r.issue_id).casefold() == issue["address"]]
        issue["origin"] = next((r.origin for r in reversed(mine) if r.origin), None)
        issue["journal_revision"] = mine[-1].revisions["current"] if mine else None
    problems = [
        *reader.problems,
        *(f"{address}: removed without a recorded transfer" for address in removed),
    ]
    if start != end:
        problems.append(f"journal advanced during export: {start} to {end}")
    result = {
        "watermarks": {"start": start, "end": end},
        "complete": not problems,
        "problems": problems,
        "removed": removed,
        "issues": issues,
    }
    return json.dumps(result), 1 if problems else 0


def _removed_issues(
    repositories: list[str], issues: list[Json], receipts: list[IssueReceipt]
) -> list[str]:
    present = {str(issue["address"]).casefold() for issue in issues}
    repos = {repo.casefold() for repo in repositories}
    return sorted(
        {
            str(receipt.issue_id)
            for receipt in receipts
            if str(receipt.issue_id).casefold().split("#")[0] in repos
            and str(receipt.issue_id).casefold() not in present
        }
    )


def _export(reader: _GitHubReader, row: Json) -> Json:
    reader.details(row, ("notes", "relations"), {})
    row["edges"] = row.pop("relations")
    row["transitions"] = reader.related(
        row, "timelineItems", _TRANSITIONS, options=_TRANSITION_TYPES
    )
    return row
