"""Validate and write GitHub sub-issue and dependency relationships."""

from typing import cast

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import link_checks as issue_link_checks
from tbhbdev.content.issue_client import (
    Client,
    GitHubClient,
    IssueRef,
    audit,
)
lazy from tbhbdev.content_model import Json


def _resolve_relationship(
    api: Client, refs: tuple[IssueRef, IssueRef], operation: str
) -> int:
    ref, other = refs
    if operation == "link_sub_issue":
        return issue_link_checks.check_sub_issue(api, ref, other)[1]
    if operation == "link_dependency":
        return issue_link_checks.check_dependency(api, ref, other)[1]
    return cast("int", api.rest("GET", other.path)["id"])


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
    return issue_journal.write_relationship(
        (parent, child),
        ("link_sub_issue", "POST", "/sub_issues", "sub_issue_id"),
        (api, caller, audit),
        _resolve_relationship,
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
    return issue_journal.write_relationship(
        (parent, child),
        ("unlink_sub_issue", "DELETE", "/sub_issue", "sub_issue_id"),
        (api, caller, audit),
        _resolve_relationship,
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
    return issue_journal.write_relationship(
        (blocked, blocker),
        ("link_dependency", "POST", "/dependencies/blocked_by", "issue_id"),
        (api, caller, audit),
        _resolve_relationship,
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
    return issue_journal.write_relationship(
        (blocked, blocker),
        ("unlink_dependency", "DELETE", "/dependencies/blocked_by", "issue_id"),
        (api, caller, audit),
        _resolve_relationship,
        dry_run=dry_run,
    )
