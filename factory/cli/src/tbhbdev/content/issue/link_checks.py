"""Check a native issue edge before it is written, and return its numeric IDs.

GitHub's sub-issue and dependency endpoints take the numeric issue ID, not the
issue number, so each check reads both endpoints and returns their IDs.
"""

from typing import TYPE_CHECKING, cast
from urllib.parse import urlparse

from tbhbdev.content import issue_client
from tbhbdev.content.model import Refused
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tbhbdev.content.issue_client import Client, IssueRef

MAX_DEPTH = 8
MAX_CHILDREN = 100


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
    api: Client,
    parent: IssueRef,
    child: IssueRef,
    parent_issue: Json,
    child_issue: Json,
) -> None:
    parent_type = _issue_type(parent_issue)
    child_type = _issue_type(child_issue)
    parent_repo = f"{parent.owner}/{parent.repo}"
    child_repo = f"{child.owner}/{child.repo}"
    parent_vis = issue_client.visibility(api, parent_repo)
    child_vis = (
        parent_vis
        if parent_repo == child_repo
        else issue_client.visibility(api, child_repo)
    )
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


def _read(api: Client, path: str, label: str, version: str | None = None) -> Json:
    try:
        issue = api.rest("GET", path)
    except issue_client.CalledProcessError:
        message = f"cannot read {label}"
        raise Refused(message) from None
    if not isinstance(issue.get("id"), int):
        message = f"cannot read {label}: no numeric issue ID"
        raise Refused(message)
    if version is not None and issue.get("updated_at") != version:
        message = f"{label} changed since it was read"
        raise Refused(message)
    return issue


def read_endpoints(
    api: Client, refs: tuple[IssueRef, IssueRef], versions: Mapping[str, str] = {}
) -> tuple[Json, Json]:
    """Resolve both native issue endpoints and check any expected versions."""
    first, second = (
        _read(api, ref.path, ref.issue_id, versions.get(ref.issue_id)) for ref in refs
    )
    for ref, issue in zip(refs, (first, second), strict=True):
        if "pull_request" in issue:
            message = f"{ref.issue_id} is a pull request. Supply a GitHub issue."
            raise Refused(message)
    return first, second


def _ancestors(api: Client, issue: Json, child_id: int) -> int:
    """Count the parents above an issue, refusing a cycle or a chain too deep."""
    depth = 0
    while url := issue.get("parent_issue_url"):
        depth += 1
        if depth > MAX_DEPTH - 2:
            message = f"the new child would sit deeper than {MAX_DEPTH} levels"
            raise Refused(message)
        issue = _read(api, urlparse(cast("str", url)).path, "an ancestor issue")
        if issue["id"] == child_id:
            message = "the link would form a cycle"
            raise Refused(message)
    return depth


def _sub_issue_count(issue: Json) -> int:
    summary = cast("Json", issue.get("sub_issues_summary") or {})
    return cast("int", summary.get("total", 0))


def _check_descendant_depth(api: Client, issue: Json, levels_left: int) -> None:
    if not _sub_issue_count(issue):
        return
    if levels_left == 0:
        message = f"the new child would sit deeper than {MAX_DEPTH} levels"
        raise Refused(message)
    path = urlparse(cast("str", issue["url"])).path
    children = cast(
        "list[Json]",
        cast("object", api.rest("GET", f"{path}/sub_issues?per_page={MAX_CHILDREN}")),
    )
    for child in children:
        _check_descendant_depth(api, child, levels_left - 1)


def check_sub_issue(
    api: Client,
    parent: IssueRef,
    child: IssueRef,
    *,
    versions: Mapping[str, str] = {},
) -> tuple[int, int]:
    """Check a sub-issue link and return the parent and child numeric IDs.

    The child must have no parent yet. The parent must be able to hold the
    child by issue type and repository visibility, hold fewer than
    ``MAX_CHILDREN`` sub-issues, and sit fewer than ``MAX_DEPTH`` levels deep
    once the child is added. The child cannot be one of the parent's
    ancestors. A version in ``versions``, keyed by ``owner/repo#number``, is
    the ``updated_at`` the caller read; a changed issue is refused.

    Raises:
        Refused: An endpoint is unreadable or changed, or a rule fails.
    """
    parent_issue, child_issue = read_endpoints(api, (parent, child), versions)
    validate_sub_issue(api, (parent, child), (parent_issue, child_issue))
    return cast("int", parent_issue["id"]), cast("int", child_issue["id"])


def validate_sub_issue(
    api: Client, refs: tuple[IssueRef, IssueRef], endpoints: tuple[Json, Json]
) -> None:
    """Check the sub-issue rules against already resolved endpoints."""
    parent, child = refs
    parent_issue, child_issue = endpoints
    if child_issue.get("parent_issue_url"):
        message = f"{child.issue_id} already has a parent"
        raise Refused(message)
    _check_sub_issue(api, parent, child, parent_issue, child_issue)
    if _sub_issue_count(parent_issue) >= MAX_CHILDREN:
        message = f"{parent.issue_id} already has {MAX_CHILDREN} sub-issues"
        raise Refused(message)
    if parent_issue["id"] == child_issue["id"]:
        message = "the link would form a cycle"
        raise Refused(message)
    depth = _ancestors(api, parent_issue, cast("int", child_issue["id"]))
    _check_descendant_depth(api, child_issue, MAX_DEPTH - 2 - depth)


def _blocked_by_cycle(api: Client, blocker: Json, blocked_id: int) -> bool:
    """Follow blocked-by edges from the blocker and look for the blocked issue."""
    seen = {cast("int", blocker["id"])}
    pending = [blocker]
    while pending:
        current = pending.pop()
        path = urlparse(cast("str", current["url"])).path
        # The REST client returns the JSON list as parsed, typed as an object.
        answer: object = api.rest("GET", f"{path}/dependencies/blocked_by?per_page=100")
        blockers = cast("list[Json]", answer)
        for found in blockers:
            found_id = cast("int", found["id"])
            if found_id == blocked_id:
                return True
            if found_id not in seen:
                seen.add(found_id)
                pending.append(found)
    return False


def exposes_private_target(api: Client, issue: IssueRef, target: IssueRef) -> bool:
    """Check whether a directional link would expose a private endpoint."""
    issue_repo = f"{issue.owner}/{issue.repo}"
    target_repo = f"{target.owner}/{target.repo}"
    return (
        issue_repo != target_repo
        and issue_client.visibility(api, target_repo) == "PRIVATE"
        and issue_client.visibility(api, issue_repo) != "PRIVATE"
    )


def check_dependency(
    api: Client,
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    versions: Mapping[str, str] = {},
) -> tuple[int, int]:
    """Check a blocked-by link and return the blocked and blocker numeric IDs.

    A public or internal issue cannot depend on a private one, because the
    link would name the private issue in the public repository. The blocker
    cannot already depend on the blocked issue, directly or through others.

    Raises:
        Refused: An endpoint is unreadable or changed, or a rule fails.
    """
    if blocked == blocker:
        message = f"{blocked.issue_id} cannot depend on itself"
        raise Refused(message)
    blocked_issue, blocker_issue = read_endpoints(api, (blocked, blocker), versions)
    if exposes_private_target(api, blocked, blocker):
        message = f"a public issue cannot depend on a private one: {blocker.issue_id}"
        raise Refused(message)
    if _blocked_by_cycle(api, blocker_issue, cast("int", blocked_issue["id"])):
        message = "the link would form a cycle"
        raise Refused(message)
    return cast("int", blocked_issue["id"]), cast("int", blocker_issue["id"])
