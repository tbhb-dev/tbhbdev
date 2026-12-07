"""Validate and write GitHub sub-issue and dependency relationships."""

from typing import cast

from tbhbdev.content import issue_journal
from tbhbdev.content.issue_client import (
    Client,
    GitHubClient,
    IssueRef,
    audit,
    visibility,
)
from tbhbdev.content_model import Json, Refused

_PLANNING_ISSUE_TYPES = frozenset({"Initiative", "Epic", "Feature"})
_LEAF_ISSUE_TYPES = frozenset({"Task", "Defect", "Chore", "Spike", "Research"})
_TASK_BARRED_PARENTS = frozenset({"Initiative", "Epic", "Task"})


def _issue_type(issue: Json) -> str | None:
    issue_type = issue.get("type")
    name = issue_type.get("name") if isinstance(issue_type, dict) else None
    return name if isinstance(name, str) else None


def _task_parent_refusal(parent_type: str | None) -> str | None:
    if parent_type in _TASK_BARRED_PARENTS:
        return f"a Task cannot have a parent of type {parent_type}"
    return None


def _check_sub_issue(
    api: Client, parent: IssueRef, child: IssueRef, issue: Json
) -> None:
    parent_type = _issue_type(api.rest("GET", parent.path))
    child_type = _issue_type(issue)
    parent_repo = f"{parent.owner}/{parent.repo}"
    child_repo = f"{child.owner}/{child.repo}"
    parent_vis = visibility(api, parent_repo)
    child_vis = parent_vis if parent_repo == child_repo else visibility(api, child_repo)
    if child_type == "Research" and parent_type != "Epic":
        message = "Research can only have an Epic parent"
    elif child_type == "Task" and (barred := _task_parent_refusal(parent_type)):
        message = barred
    elif parent_vis != "PRIVATE" or child_vis == "PRIVATE":
        return
    elif child_type in _PLANNING_ISSUE_TYPES:
        message = f"a private parent cannot have a public {child_type} child"
    elif child_type not in _LEAF_ISSUE_TYPES:
        message = "a public child of a private parent must have a recognized issue type"
    elif parent_type != "Feature":
        message = "only a private Feature can have a public leaf child"
    else:
        return
    message = f"Cannot link {child.issue_id} under {parent.issue_id}: {message}"
    raise Refused(message)


def _resolve_relationship(
    api: Client, refs: tuple[IssueRef, IssueRef], operation: str
) -> int:
    ref, other = refs
    issue = api.rest("GET", other.path)
    if operation == "link_sub_issue":
        _check_sub_issue(api, ref, other, issue)
    return cast("int", issue["id"])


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
