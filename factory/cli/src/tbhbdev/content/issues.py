"""Scan and audit GitHub issue and project writes."""

import re
import subprocess  # nosec B404
from contextlib import suppress
from functools import cache, partial
from html import unescape
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote

from tbhbdev.content.issue import create as issue_create
from tbhbdev.content.issue import decision_validity as issue_decision_validity
from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import link_edges as issue_link_edges
from tbhbdev.content.issue import projects as issue_projects
from tbhbdev.content.issue import relationships as issue_relationships
from tbhbdev.content.issue import roll_up as issue_roll_up
from tbhbdev.content.issue import transitions as issue_transitions
from tbhbdev.content.issue import work_notes as issue_work_notes
from tbhbdev.content.issue.projects import ProjectFields
from tbhbdev.content.issue.transitions import OPEN_WORK_STATUSES, TransitionContext
from tbhbdev.content.issue.work_notes import WORK_NOTE_KINDS, WorkNote
from tbhbdev.content.issue_client import (
    Client,
    GitHubClient,
    IssueRef,
    check_private_and_prose,
)
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.model import Refused, normalize, split_issue_record
from tbhbdev.content.vet import check, check_close, format_refusal
from tbhbdev.guard import secret_scan
from tbhbdev.support.git import git
from tbhbdev.support.resolve import resolve
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "ADD_ITEM",
    "OPEN_WORK_STATUSES",
    "SET_FIELD",
    "WORK_NOTE_KINDS",
    "Client",
    "Edge",
    "EdgeKind",
    "GitHubClient",
    "IssueRef",
    "ProjectFields",
    "Refused",
    "TransitionContext",
    "WorkNote",
    "add_comment",
    "add_to_project",
    "change_decision",
    "close_issue",
    "create_issue",
    "issue_create",
    "issue_journal",
    "link_dependency",
    "link_sub_issue",
    "move_issue",
    "reopen_issue",
    "repair_roll_up",
    "roll_up_ancestors",
    "split_issue_record",
    "unlink_dependency",
    "unlink_sub_issue",
    "update_comment",
]

ADD_ITEM = issue_journal.ADD_ITEM
SET_FIELD = issue_journal.SET_FIELD
Edge = issue_link_edges.Edge
EdgeKind = issue_link_edges.Kind

_REQUESTS_APP_TYPES = frozenset({"Decision", "Request"})
_REPO_REFERENCE = re.compile(
    r"(?<![\w./-])(?:https?://github\.com/)?(?P<repo>[a-z0-9-]+/[a-z0-9_.-]+)"
    r"(?:#[0-9]+\b|/(?:issues|pull|actions)(?![\w.-]))",
    re.IGNORECASE,
)
_FRONTMATTER = re.compile(
    r"\A(---\r?\n)(.*?)(?=^---[ \t]*(?:\r?\n|$))", re.MULTILINE | re.DOTALL
)
_ORIGIN = re.compile(
    r"""^(?:origin|"origin"|'origin'):[^\n]*(?:\n[ \t][^\n]*)*\n?""", re.MULTILINE
)


def _client(
    client: Client | None,
    repository: str,
    *,
    projects: bool = False,
    app: str = "issues",
) -> Client:
    if client is not None:
        return client
    api = GitHubClient()
    if isinstance(GitHubClient, type) and isinstance(api, GitHubClient):
        api.configure(repository, projects=projects, app=app)
    return api


def _scan(text: str, what: str, visibility: str) -> None:
    """Refuse text when the secret scan finds a match or cannot run."""
    try:
        code, top = git("rev-parse", "--show-toplevel")
        root = Path(top) if code == 0 else Path.cwd()
        tool = resolve("gitleaks", root, unwrapped=True)
        secret_scan.scan(text, what, root=root, gitleaks=tool, visibility=visibility)
    except secret_scan.FindingRefusal as exc:
        raise Refused(str(exc)) from None
    except SystemExit, OSError, UnicodeError, subprocess.TimeoutExpired:
        message = f"cannot scan {what} for secrets"
        raise Refused(message) from None


def _outgoing_body(text: str) -> str:
    """Remove source-only frontmatter while keeping the remaining text as written."""
    return _FRONTMATTER.sub(lambda match: match[1] + _ORIGIN.sub("", match[2]), text)


def _check_text(
    api: Client, text: str, what: str, visibility: str, *, repo: str = ""
) -> None:
    _scan(text, what, visibility)
    decoded = unquote(unescape(text))
    check_private_and_prose(text, what, visibility)
    references = {match["repo"] for match in _REPO_REFERENCE.finditer(decoded)}
    for reference in sorted(references - {repo}):
        with suppress(Refused, OSError, ValueError, subprocess.CalledProcessError):
            if _visibility(api, reference) == "PUBLIC":
                continue
        message = (
            f"refusing {what}: cannot confirm that a repository reference "
            "is public. Keep the draft for its private destination."
        )
        raise Refused(message)


def check_outgoing(api: Client, text: str, what: str, repo: str) -> None:
    """Run the outgoing-text guard on text bound for REPO, as an issue comment is.

    Raises:
        Refused: The scan or a visibility check refuses the text.
    """
    _check_text(api, text, what, _visibility(api, repo), repo=repo)


def create_issue(  # noqa: PLR0913 -- Public plugin interface.
    repo: str,
    title: str,
    body: str,
    *,
    issue_type: str,
    labels: Sequence[str] = (),
    fields: ProjectFields | None = None,
    project: str | None = None,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> IssueRef | Json:
    app = "requests" if issue_type in _REQUESTS_APP_TYPES else "issues"
    api = _client(client, repo, projects=project is not None, app=app)
    visibility = _visibility(api, repo)
    body = _outgoing_body(body)
    labels = list(labels)
    for text, what in (
        (title, "issue title"),
        (body, "issue body"),
        (issue_type, "issue type"),
        *((label, "issue label") for label in labels),
    ):
        _check_text(api, text, what, visibility, repo=repo)
    if project is not None and fields:
        issue_projects.check_project_fields(
            api, project, fields, check_text=_check_text
        )
    payload: Json = {
        "title": title,
        "body": body,
        "type": issue_type,
        "labels": labels,
    }
    if dry_run:
        if project is None:
            return payload
        preview = issue_journal.project_preview(
            project, "<created-issue-node-id>", fields
        )
        return {"issue": payload, "project": preview}
    return issue_create.create_issue((api, repo, payload, caller), (project, fields))


def add_comment(
    ref: IssueRef,
    text: str | WorkNote,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Scan and audit an issue comment, with a durable ID for a work note."""
    api = _client(client, f"{ref.owner}/{ref.repo}")
    if isinstance(text, str):
        return _write_text(ref, (api, caller), text, None, dry_run=dry_run)
    return issue_work_notes.add_work_note(
        ref, text, (api, caller), (_check_text, check), dry_run=dry_run
    )


def update_comment(
    ref: IssueRef,
    comment_id: int,
    text: str,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
) -> Json | None:
    """Edit an existing issue comment after running the outgoing-text guard."""
    repo = f"{ref.owner}/{ref.repo}"
    api = _client(client, repo)
    body = _outgoing_body(text)
    path = f"/repos/{repo}/issues/comments/{comment_id}"

    def validate(_pending: Sequence[str]) -> None:
        check_outgoing(api, body, "issue comment", repo)

    inputs = {"comment_id": comment_id, "body": body}
    with issue_journal.write_request(
        (ref,), "update_comment", inputs, ("update_comment",), validate
    ) as state:
        journal, receipt = state or (None, None)
        if receipt is not None and not receipt.pending_steps:
            return None
        api.rest("PATCH", path, {"body": body})
        _audit(ref, "update_comment", "pass", caller=caller)
        if journal is not None and receipt is not None:
            journal.advance(receipt, "update_comment", ref.issue_id)
    return None


def close_issue(  # noqa: PLR0913 -- Public plugin interface.
    ref: IssueRef,
    reason: str,
    *,
    comment: str | None = None,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    state_reason = {
        "completed": "completed",
        "not-planned": "not_planned",
        "duplicate": "duplicate",
    }[reason]
    api = _client(client, f"{ref.owner}/{ref.repo}")
    result = _write_text(ref, (api, caller), comment, state_reason, dry_run=dry_run)
    if not dry_run:
        roll_up_ancestors(ref, client=api, caller=caller)
    return result


def _check_completed_close(api: Client, ref: IssueRef) -> None:
    body = api.rest("GET", ref.path).get("body") or ""
    draft = normalize(f"# Issue\n\n{body}", object="issue", variant="", metadata={})
    if refusals := check_close(draft):
        raise Refused("\n".join(map(format_refusal, refusals)))


def _write_text(
    ref: IssueRef,
    context: tuple[Client, str],
    comment: str | None,
    state_reason: str | None,
    *,
    dry_run: bool,
) -> Json | None:
    api, _ = context
    writes: dict[str, Json] = {}
    if comment is not None:
        comment = _outgoing_body(comment)
        writes["add_comment"] = {"body": comment}
    if state_reason is not None:
        writes["close_issue"] = {"state": "closed", "state_reason": state_reason}

    def validate(pending: Sequence[str]) -> None:
        # The initial close check covers both steps in a close receipt.
        if state_reason == "completed" and len(pending) == len(writes):
            _check_completed_close(api, ref)
        if comment is not None and "add_comment" in pending:
            check_outgoing(api, comment, "issue comment", f"{ref.owner}/{ref.repo}")

    if dry_run:
        validate(tuple(writes))
        if comment is not None and state_reason is not None:
            return {"comment": writes["add_comment"], "issue": writes["close_issue"]}
        return next(iter(writes.values()))
    with issue_journal.write_request(
        (ref,), "write_text", writes, tuple(writes), validate
    ) as state:
        issue_journal.apply_text_writes(ref, writes, (*context, _audit), state)
    return None


def change_decision(
    change: issue_decision_validity.Change,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
) -> Json:
    """Check every endpoint, then write the change with the requests App."""
    apis = cache(partial(_client, client, app="requests"))
    return issue_decision_validity.change_decision(change, apis, (_check_text, caller))


def link_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    # Mutmut's wrapper binds this default before calling a mutant.
    caller: str = "tbhbdev",  # pragma: no mutate
    dry_run: bool = False,
) -> Json | None:
    """Delegate sub-issue linking to issue_relationships using issues.GitHubClient."""
    api = _client(client, f"{parent.owner}/{parent.repo}")
    return issue_relationships.link_sub_issue(
        parent, child, client=api, caller=caller, dry_run=dry_run
    )


def unlink_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Delegate sub-issue unlinking to issue_relationships using issues.GitHubClient."""
    api = _client(client, f"{parent.owner}/{parent.repo}")
    return issue_relationships.unlink_sub_issue(
        parent, child, client=api, caller=caller, dry_run=dry_run
    )


def link_dependency(
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Delegate dependency linking to issue_relationships using issues.GitHubClient."""
    api = _client(client, f"{blocked.owner}/{blocked.repo}")
    return issue_relationships.link_dependency(
        blocked, blocker, client=api, caller=caller, dry_run=dry_run
    )


def unlink_dependency(
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Delegate dependency unlinking to issue_relationships via issues.GitHubClient."""
    api = _client(client, f"{blocked.owner}/{blocked.repo}")
    return issue_relationships.unlink_dependency(
        blocked, blocker, client=api, caller=caller, dry_run=dry_run
    )


def write_duplicate(
    issue: IssueRef, target: IssueRef, *, remove: bool, dry_run: bool
) -> Edge:
    """Write and audit a duplicate relationship, journaled under the active request."""
    api = _client(None, f"{issue.owner}/{issue.repo}")
    edge = Edge.between(EdgeKind.DUPLICATE, issue, target)
    if dry_run:
        issue_link_edges.check_duplicate(api, issue, target, remove=remove)
        return edge
    operation = "unlink_duplicate" if remove else "link_duplicate"
    steps = (operation, "reopen_duplicate") if remove else (operation,)
    checked: list[tuple[str, str]] = []

    def validate(_pending: Sequence[str]) -> None:
        checked.append(
            issue_link_edges.check_duplicate(api, issue, target, remove=remove)
        )

    with issue_journal.write_request(
        (issue, target),
        operation,
        {"endpoint": target.issue_id},
        steps,
        validate,
    ) as state:
        journal, receipt = state or (None, None)
        closed = True
        for step in steps if receipt is None else receipt.pending_steps:
            try:
                closed = _send_duplicate_step(api, checked[-1], step, closed=closed)
            except RuntimeError:
                if journal is not None and receipt is not None and step == steps[0]:
                    journal.release(receipt, issue.issue_id)
                raise
            if step == operation:
                _audit(issue, operation, caller="tbhbdev issue")
            if journal is not None and receipt is not None:
                receipt = journal.advance(receipt, step, issue.issue_id)
    return edge


def _send_duplicate_step(
    api: Client, node_ids: tuple[str, str], step: str, *, closed: bool
) -> bool:
    """Send one duplicate write and say whether the issue is still closed."""
    if step == "link_duplicate":
        issue_link_edges.mark_duplicate(api, node_ids)
    elif step == "unlink_duplicate":
        return issue_link_edges.unmark_duplicate(api, node_ids)
    elif closed:
        issue_link_edges.reopen_duplicate(api, node_ids)
    return closed


def add_to_project(  # noqa: PLR0913 -- Public plugin interface.
    ref: IssueRef,
    project: str,
    fields: ProjectFields | None = None,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Accept a project node ID and field IDs mapped to GraphQL field values."""
    api = _client(client, f"{ref.owner}/{ref.repo}", projects=True)
    return issue_projects.add_to_project(
        ref, project, fields, (api, caller, _check_text), dry_run=dry_run
    )


def move_issue(
    ref: IssueRef, status: str, reason: str, *, ctx: TransitionContext | None = None
) -> Json:
    """Move an open issue to a new Work status with a reason and one note."""
    opts = ctx or TransitionContext()
    api = _client(opts.client, f"{ref.owner}/{ref.repo}", projects=True)
    result = issue_transitions.move_issue(
        ref, status, reason, (api, _check_text), ctx=opts
    )
    if status == "In progress" and not opts.dry_run:
        roll_up_ancestors(ref, client=api, caller=opts.caller)
    return result


def reopen_issue(
    ref: IssueRef,
    *,
    status: str = "Backlog",
    reason: str | None = None,
    ctx: TransitionContext | None = None,
) -> Json:
    """Reopen a closed issue, restore an open Work status, and append one note."""
    opts = ctx or TransitionContext()
    api = _client(opts.client, f"{ref.owner}/{ref.repo}", projects=True)
    return issue_transitions.reopen_issue(
        ref, (api, _check_text), status=status, reason=reason, ctx=opts
    )


def roll_up_ancestors(
    ref: IssueRef, *, client: Client | None = None, caller: str = "tbhbdev"
) -> list[str]:
    """Move each Ready Epic or Initiative above ref to In progress."""
    api = _client(client, f"{ref.owner}/{ref.repo}", projects=True)
    return issue_roll_up.roll_up_ancestors(ref, (api, _check_text), caller)


def repair_roll_up(
    ref: IssueRef, *, client: Client | None = None, caller: str = "tbhbdev"
) -> list[str]:
    """Move each Ready Epic or Initiative in ref's tree that has started work."""
    api = _client(client, f"{ref.owner}/{ref.repo}", projects=True)
    return issue_roll_up.repair_roll_up(ref, (api, _check_text), caller)


check_text = _check_text
resolve_client = _client
