"""Export every issue in the authorized inventory with its private origin."""

import json
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import argparse
lazy from collections.abc import Callable

from tbhbdev import adr_decision_trail
from tbhbdev.content.issue import transfer as issue_transfer
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.issue.read import _ISSUE_FIELDS, _GitHubReader
from tbhbdev.content.issue.read_graphql import inline_connection, inline_fields
from tbhbdev.content.model import Refused

if TYPE_CHECKING:
    from tbhbdev.content.issue.journal import IssueReceipt
    from tbhbdev.support.json import Json

_TRANSITIONS = (
    "__typename ... on ClosedEvent { createdAt } ... on ReopenedEvent { createdAt }"
)
_TRANSITION_TYPES = ", itemTypes: [CLOSED_EVENT, REOPENED_EVENT]"
_PAYLOADS = {
    "plan_order",
    "leases",
    "retries",
    "timers",
    "seen_revisions",
    "completed_keys",
    "watcher_history",
    "picker",
    "precedent",
}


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
    export.add_argument(
        "--recovery", type=Path, metavar="DIR", help="Seal with the local checkpoint."
    )
    export.add_argument(
        "--decision",
        metavar="ID",
        help="Export one Decision, the endpoints of its links, and its evidence.",
    )


def run_if_requested(args: argparse.Namespace) -> int | None:
    """Run the export verb, or defer to the transfer module's verbs."""
    if args.verb != "export":
        return issue_transfer.run_if_requested(args)
    result = _run(args)
    if args.recovery is not None and result["complete"]:
        result["repositories"] = sorted({repo.casefold() for repo in args.repo})
        try:
            root: Path = args.recovery
            manifest = json.loads((root / "manifest.json").read_bytes())
            _verify_interval(manifest, result)
            payloads = _verified_payloads(
                manifest,
                lambda name, page: (root / f"{name}-{page}.json").read_bytes().decode(),
            )
            manifest["issues"] = _issue_inventory(cast("list[Json]", result["issues"]))
            result.update(
                manifest=manifest, manifest_sha256=_digest(manifest), payloads=payloads
            )
        except (OSError, ValueError, Refused) as exc:
            result["complete"] = False
            cast("list[str]", result["problems"]).append(str(exc))
    print(json.dumps(result))
    return 0 if result["complete"] else 1


def _run(args: argparse.Namespace) -> Json:
    journal = IssueJournal()
    start = journal.watermark()
    reader = _GitHubReader()
    fields = inline_fields(
        _ISSUE_FIELDS,
        ("notes", "relations"),
        extra=(
            inline_connection("timelineItems", _TRANSITIONS, options=_TRANSITION_TYPES),
        ),
    )
    issues = [
        _export(reader, row) for row in reader.summaries(args.repo, None, fields=fields)
    ]
    with journal.lock_ids(["watermark"]):
        end = journal.watermark()
        receipts = journal.receipts()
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
    if args.recovery is not None and any(r.pending_steps for r in receipts):
        problems.append("issue journal has pending writes")
    scoped: Json = {}
    if args.decision is not None:
        issues, decisions = adr_decision_trail.export_trail(issues, args.decision)
        scoped["decisions"] = decisions
    return {
        "watermarks": {"start": start, "end": end},
        "complete": not problems,
        "problems": problems,
        "removed": removed,
        "issues": issues,
    } | scoped


def _digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return sha256(raw).hexdigest()


def _issue_inventory(issues: list[Json]) -> Json:
    return {"count": len(issues), "sha256": _digest(issues)}


def _verify_interval(manifest: Json, export: Json) -> None:
    if not isinstance(manifest, dict) or manifest.get("repositories") != export.get(
        "repositories"
    ):
        msg = "recovery manifest repository scope does not match the export"
        raise Refused(msg)
    watermarks = cast("Json", export.get("watermarks"))
    match watermarks:
        case {"start": int(start), "end": int(end)} if (
            type(start) is int and type(end) is int and 0 <= start == end
        ):
            pass
        case _:
            msg = "recovery bundle needs a stable issue journal watermark"
            raise Refused(msg)
    if manifest.get("watermarks") != watermarks:
        msg = "recovery manifest watermarks do not match the export"
        raise Refused(msg)
    issues = cast("list[Json]", export["issues"])
    revisions = {
        str(issue.get("address")): {
            "node_id": issue.get("node_id"),
            "github": issue.get("revisions"),
            "journal": issue.get("journal_revision"),
        }
        for issue in issues
    }
    if len(revisions) != len(issues) or manifest.get("revisions") != revisions:
        msg = "recovery manifest issue revisions do not match the export"
        raise Refused(msg)
    index = manifest.get("payloads")
    if not isinstance(index, dict) or index.keys() != _PAYLOADS:
        msg = "recovery manifest must list every recovery payload"
        raise Refused(msg)


def _verified_payloads(
    manifest: Json, read_page: Callable[[str, int], object]
) -> dict[str, list[str]]:
    index = cast("dict[str, Json]", manifest["payloads"])
    payloads: dict[str, list[str]] = {}
    for name, entry in index.items():
        match entry:
            case {"count": int(count), "pages": list(hashes)} if type(count) is int:
                pass
            case _:
                msg = f"{name}: expected a record count and ordered page hashes"
                raise Refused(msg)
        pages: list[str] = []
        seen = 0
        for number, expected in enumerate(cast("list[object]", hashes), 1):
            page = read_page(name, number)
            if (
                not isinstance(page, str)
                or sha256(page.encode()).hexdigest() != expected
            ):
                msg = f"{name} page {number}: sha256 mismatch"
                raise Refused(msg)
            records = json.loads(page)
            if not isinstance(records, list):
                msg = f"{name} page {number}: expected a JSON array"
                raise Refused(msg)
            seen += len(records)
            pages.append(page)
        if seen != count:
            msg = f"{name}: expected {count} records, found {seen}"
            raise Refused(msg)
        payloads[name] = pages
    return payloads


def seal_problem(export: Json) -> str | None:
    """Verify the manifest, interval, and payloads of a sealed export."""
    match export:
        case {
            "complete": True,
            "problems": [],
            "removed": [],
            "manifest": dict(manifest),
            "manifest_sha256": str(digest),
            "issues": list(issues),
            "payloads": dict(payloads),
        }:
            pass
        case _:
            return "incomplete recovery seal"
    if _digest(manifest) != digest:
        return "recovery manifest sha256 mismatch"
    if manifest.get("issues") != _issue_inventory(issues):
        return "recovery issue payload count or sha256 mismatch"
    try:
        _verify_interval(manifest, export)
        checked = _verified_payloads(manifest, lambda name, n: payloads[name][n - 1])
    except (AttributeError, LookupError, Refused, TypeError, ValueError) as exc:
        return f"invalid recovery payload: {exc}"
    return None if checked == payloads else "recovery payload inventory mismatch"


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
    row["transitions"] = reader.connection(
        row, "timelineItems", _TRANSITIONS, options=_TRANSITION_TYPES
    )
    return row
