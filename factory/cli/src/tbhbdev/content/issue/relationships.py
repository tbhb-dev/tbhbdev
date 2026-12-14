"""Validate and write GitHub sub-issue and dependency relationships."""

from http import HTTPStatus
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import link_checks as issue_link_checks
from tbhbdev.content.issue_client import (
    CalledProcessError,
    Client,
    GitHubClient,
    IssueRef,
    audit,
    http_status,
)
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Sequence

_PAGE_SIZE = 100


def _resolve_relationship(
    api: Client, refs: tuple[IssueRef, IssueRef], operation: str
) -> int:
    ref, other = refs
    if operation == "link_sub_issue":
        return issue_link_checks.check_sub_issue(api, ref, other)[1]
    if operation == "link_dependency":
        return issue_link_checks.check_dependency(api, ref, other)[1]
    return cast("int", api.rest("GET", other.path)["id"])


def _edge_absent(api: Client, path: str, endpoint: IssueRef, github_id: int) -> bool:
    """Verify the read credential can see the target and check every edge page."""
    if api.rest("GET", endpoint.path).get("id") != github_id:
        return False
    page = 1
    while True:
        edges: object = api.rest("GET", f"{path}?per_page={_PAGE_SIZE}&page={page}")
        if not isinstance(edges, list):
            return False
        if any(edge["id"] == github_id for edge in cast("list[Json]", edges)):
            return False
        if len(edges) < _PAGE_SIZE:
            return True
        page += 1


def _send_relationship(
    api: Client,
    refs: tuple[IssueRef, IssueRef],
    route: tuple[str, str, str, str],
    github_id: int,
    *,
    replay: bool,
) -> None:
    ref, other = refs
    operation, method, suffix, field = route
    path = f"{ref.path}{suffix}"
    try:
        if operation == "unlink_dependency":
            api.rest(method, f"{path}/{github_id}")
        else:
            api.rest(method, path, {field: github_id})
    except CalledProcessError as exc:
        if not replay or method != "DELETE" or http_status(exc) != HTTPStatus.NOT_FOUND:
            raise
        listing = f"{ref.path}/sub_issues" if field == "sub_issue_id" else path
        if not _edge_absent(api, listing, other, github_id):
            raise


def _write_relationship(
    refs: tuple[IssueRef, IssueRef],
    route: tuple[str, str, str, str],
    api: Client,
    caller: str,
    *,
    dry_run: bool,
) -> Json | None:
    """Resolve an endpoint and send the pending relationship mutation."""
    ref, other = refs
    operation, _, _, field = route
    steps = ("resolve_endpoint", operation)
    resolved: dict[str, int] = {}

    def validate(pending: Sequence[str]) -> None:
        if steps[0] in pending:
            resolved["github_id"] = _resolve_relationship(api, refs, operation)

    if dry_run:
        validate(steps)
        return {field: resolved["github_id"]}
    with issue_journal.write_request(
        refs,
        operation,
        {"endpoint": other.issue_id},
        steps,
        validate,
    ) as state:
        ledger, receipt = state or (None, None)
        if receipt is not None and not receipt.pending_steps:
            return None
        if ledger is not None and receipt is not None and resolved:
            receipt = ledger.advance(receipt, steps[0], ref.issue_id, data=resolved)
        github_id = cast(
            "int", (receipt.data if receipt is not None else resolved)["github_id"]
        )
        _send_relationship(api, refs, route, github_id, replay=not resolved)
        audit(ref, operation, caller=caller)
        if ledger is not None and receipt is not None:
            ledger.advance(receipt, operation, ref.issue_id)
    return None


def link_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    # Mutmut's wrapper binds this default before calling a mutant.
    caller: str = "tbhbdev",  # pragma: no mutate
    dry_run: bool = False,
) -> Json | None:
    """Check issue types and repository visibility before adding a sub-issue.

    Research requires an Epic parent. A Task cannot have an Initiative, Epic,
    or Task parent. The visibility check allows links with
    a public parent or a private child. A private parent can have a public
    child only when the parent is a Feature and the child is a Task, Defect,
    Chore, or Spike. These checks apply in dry runs. The link cannot check
    whether the child's text carries private detail. The public child's title
    and body already pass the public-repository scan at creation.
    """
    api = client if client is not None else GitHubClient()
    return _write_relationship(
        (parent, child),
        ("link_sub_issue", "POST", "/sub_issues", "sub_issue_id"),
        api,
        caller,
        dry_run=dry_run,
    )


def unlink_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Remove a child from its parent issue."""
    api = client if client is not None else GitHubClient()
    return _write_relationship(
        (parent, child),
        ("unlink_sub_issue", "DELETE", "/sub_issue", "sub_issue_id"),
        api,
        caller,
        dry_run=dry_run,
    )


def link_dependency(
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Add a blocker to an issue."""
    api = client if client is not None else GitHubClient()
    return _write_relationship(
        (blocked, blocker),
        ("link_dependency", "POST", "/dependencies/blocked_by", "issue_id"),
        api,
        caller,
        dry_run=dry_run,
    )


def unlink_dependency(
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Remove a blocker from an issue."""
    api = client if client is not None else GitHubClient()
    return _write_relationship(
        (blocked, blocker),
        ("unlink_dependency", "DELETE", "/dependencies/blocked_by", "issue_id"),
        api,
        caller,
        dry_run=dry_run,
    )
