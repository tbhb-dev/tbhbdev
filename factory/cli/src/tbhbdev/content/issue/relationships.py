"""Validate and write GitHub sub-issue and dependency relationships."""

from subprocess import CalledProcessError  # nosec B404
from typing import cast
lazy from collections.abc import Sequence

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import link_checks as issue_link_checks
from tbhbdev.content.issue_client import (
    Client,
    IssueRef,
    audit,
)
lazy from tbhbdev.support.json import Json

type _Reservation = tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt, bool]


def _resolve_relationship(
    api: Client, refs: tuple[IssueRef, IssueRef], operation: str
) -> int:
    ref, other = refs
    if operation == "link_sub_issue":
        return issue_link_checks.check_sub_issue(api, ref, other)[1]
    if operation == "link_dependency":
        return issue_link_checks.check_dependency(api, ref, other)[1]
    return cast("int", api.rest("GET", other.path)["id"])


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
        return {field: _resolve_relationship(api, refs, operation)}
    with issue_journal.write_request(
        refs, operation, {"endpoint": other.issue_id}, steps, validate
    ) as state:
        journal, receipt = state or (None, None)
        if receipt is not None and not receipt.pending_steps:
            return None
        if journal is not None and receipt is not None and resolved:
            receipt = journal.advance(receipt, steps[0], ref.issue_id, data=resolved)
        data = receipt.data if receipt is not None else resolved
        reservation = (
            (journal, receipt, bool(resolved)) if journal and receipt else None
        )
        _send_relationship(api, ref, route, cast("int", data["github_id"]), reservation)
        audit(ref, operation, caller=caller)
        if journal is not None and receipt is not None:
            journal.advance(receipt, operation, ref.issue_id)
    return None


def _send_relationship(
    api: Client,
    ref: IssueRef,
    route: tuple[str, str, str, str],
    github_id: int,
    reservation: _Reservation | None,
) -> None:
    operation, method, suffix, field = route
    try:
        if operation == "unlink_dependency":
            api.rest(method, f"{ref.path}{suffix}/{github_id}")
        else:
            api.rest(method, f"{ref.path}{suffix}", {field: github_id})
    except CalledProcessError as exc:
        if reservation is None:
            raise
        journal, receipt, first_send = reservation
        rejected = first_send and "(HTTP 4" in str(exc.stderr or "")
        # An unlink has one mutation. A retry after an applied DELETE can get 404.
        if rejected or operation == "unlink_sub_issue":
            journal.release(receipt, ref.issue_id)
        raise


def link_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client,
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
    return _write_relationship(
        (parent, child),
        ("link_sub_issue", "POST", "/sub_issues", "sub_issue_id"),
        client,
        caller,
        dry_run=dry_run,
    )


def unlink_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Remove a child from its parent issue."""
    return _write_relationship(
        (parent, child),
        ("unlink_sub_issue", "DELETE", "/sub_issue", "sub_issue_id"),
        client,
        caller,
        dry_run=dry_run,
    )


def link_dependency(
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Add a blocker to an issue."""
    return _write_relationship(
        (blocked, blocker),
        ("link_dependency", "POST", "/dependencies/blocked_by", "issue_id"),
        client,
        caller,
        dry_run=dry_run,
    )


def unlink_dependency(
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Remove a blocker from an issue."""
    return _write_relationship(
        (blocked, blocker),
        ("unlink_dependency", "DELETE", "/dependencies/blocked_by", "issue_id"),
        client,
        caller,
        dry_run=dry_run,
    )
