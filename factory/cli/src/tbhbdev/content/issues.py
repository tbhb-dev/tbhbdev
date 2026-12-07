"""Scan and audit GitHub issue and project writes."""

import re
import subprocess  # nosec B404
from contextlib import suppress
from html import unescape
from typing import TYPE_CHECKING, cast
from urllib.parse import unquote

from tbhbdev.content import (
    issue_create,
    issue_journal,
    issue_projects,
    issue_relationships,
    issue_transitions,
    issue_work_notes,
)
from tbhbdev.content.issue_client import Client, GhClient, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.issue_projects import ProjectFields
from tbhbdev.content.issue_relationships import _issue_type
from tbhbdev.content.issue_transitions import (
    OPEN_WORK_STATUSES,
    TransitionContext,
    _read_field_values,
)
from tbhbdev.content.issue_work_notes import WORK_NOTE_KINDS, WorkNote
from tbhbdev.content_model import Json, Refused, normalize, split_issue_record
from tbhbdev.content_vet import check, check_close, format_refusal
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request.tools import find_tool, root

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "ADD_ITEM",
    "OPEN_WORK_STATUSES",
    "SET_FIELD",
    "WORK_NOTE_KINDS",
    "Client",
    "GhClient",
    "IssueRef",
    "Json",
    "ProjectFields",
    "Refused",
    "TransitionContext",
    "WorkNote",
    "add_comment",
    "add_to_project",
    "close_issue",
    "create_issue",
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

_VAULT_ONLY_REPO = "tbhb-dev/tbhbdev"
_PRIVATE_PATH = re.compile(
    r"(?<![\w.-])(?:(?:Decisions|Reports|Designs|Plans|Issues)[\\/]"
    r"|(?:\.bazel_env|\.local[\\/](?:bin|share[\\/](?:mise|tbhbdev)"
    r"|state[\\/](?:tbhbdev|tbhb)))(?![\w.-]))"
)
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
    client: Client | None, repository: str, *, projects: bool = False
) -> Client:
    if client is not None:
        return client
    api = GhClient()
    if isinstance(GhClient, type) and isinstance(api, GhClient):
        api.configure(repository, projects=projects)
    return api


def _scan(text: str, what: str, visibility: str) -> None:
    try:
        secret_scan.scan(
            text,
            what,
            root=root(),
            gitleaks=find_tool("gitleaks", unwrapped=True),
            visibility=visibility,
        )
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
    if visibility != "PRIVATE" and _PRIVATE_PATH.search(decoded):
        message = (
            f"refusing {what}: private path. Keep the draft for a private destination."
        )
        raise Refused(message)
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
    if repo == _VAULT_ONLY_REPO:
        message = (
            f"{_VAULT_ONLY_REPO} uses the local vault as its issue tracker; "
            "create a local issue file instead of a GitHub issue"
        )
        raise Refused(message)
    api = _client(client, repo, projects=project is not None)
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
    repo = f"{ref.owner}/{ref.repo}"
    api = _client(client, repo)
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
    api = _client(client, f"{ref.owner}/{ref.repo}")
    body = _outgoing_body(text)
    payload: Json = {"body": body}
    path = f"/repos/{ref.owner}/{ref.repo}/issues/comments/{comment_id}"

    repo = f"{ref.owner}/{ref.repo}"

    def validate(_pending: Sequence[str]) -> None:
        _check_text(api, body, "issue comment", _visibility(api, repo), repo=repo)

    inputs = {"comment_id": comment_id, **payload}
    with issue_journal.write_request(
        (ref,), "update_comment", inputs, ("update_comment",), validate
    ) as state:
        journal, receipt = state or (None, None)
        if receipt is not None and not receipt.pending_steps:
            return None
        api.rest("PATCH", path, payload)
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
        message = "\n".join(map(format_refusal, refusals))
        raise Refused(message)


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
            repo = f"{ref.owner}/{ref.repo}"
            _check_text(
                api, comment, "issue comment", _visibility(api, repo), repo=repo
            )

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


def link_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    # Mutmut's wrapper binds this default before calling a mutant.
    caller: str = "tbhbdev",  # pragma: no mutate
    dry_run: bool = False,
) -> Json | None:
    """Delegate sub-issue linking to issue_relationships using issues.GhClient."""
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
    """Delegate sub-issue unlinking to issue_relationships using issues.GhClient."""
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
    """Delegate dependency linking to issue_relationships using issues.GhClient."""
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
    """Delegate dependency unlinking to issue_relationships using issues.GhClient."""
    api = _client(client, f"{blocked.owner}/{blocked.repo}")
    return issue_relationships.unlink_dependency(
        blocked, blocker, client=api, caller=caller, dry_run=dry_run
    )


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


_ROLL_UP_TYPES = frozenset({"Epic", "Initiative"})
_STARTED_STATUSES = frozenset({"In progress", "In review"})
_ISSUE_URL = re.compile(
    r"/repos/(?P<owner>[^/]+)/(?P<repo>[^/]+)/issues/(?P<number>\d+)$"
)
_PAGE_SIZE = 100


def _ref_from_url(url: object) -> IssueRef | None:
    match = _ISSUE_URL.search(url) if isinstance(url, str) else None
    return match and IssueRef(match["owner"], match["repo"], int(match["number"]))


def _roll_up(
    target: tuple[Client, str], ref: IssueRef, issue: Json, values: dict[str, str]
) -> bool:
    """Move a Ready Epic or Initiative to In progress; report whether it moved."""
    ready = values.get("Readiness") == "Ready" and values.get("Work status") == "Todo"
    if _issue_type(issue) not in _ROLL_UP_TYPES or not ready:
        return False
    api, caller = target
    ctx = TransitionContext(client=api, caller=caller)
    reason = "An issue under this one started or closed."
    issue_transitions.move_issue(
        ref, "In progress", reason, (api, _check_text), ctx=ctx
    )
    return True


def roll_up_ancestors(
    ref: IssueRef, *, client: Client | None = None, caller: str = "tbhbdev"
) -> list[str]:
    """Move each Ready Epic or Initiative above ref to In progress.

    Only a Todo ancestor whose Readiness is Ready moves, so an ancestor never
    moves backward and is never closed. Return the ids of the issues moved.
    """
    api = _client(client, f"{ref.owner}/{ref.repo}", projects=True)
    moved: list[str] = []
    issue = api.rest("GET", ref.path)
    while (parent := _ref_from_url(issue.get("parent_issue_url"))) is not None:
        issue = api.rest("GET", parent.path)
        if _roll_up((api, caller), parent, issue, _read_field_values(api, parent)):
            moved.append(parent.issue_id)
    return moved


def _sub_issues(api: Client, ref: IssueRef) -> list[IssueRef]:
    found: list[IssueRef] = []
    page = 1
    while True:
        path = f"{ref.path}/sub_issues?per_page={_PAGE_SIZE}&page={page}"
        children = cast("list[Json]", cast("object", api.rest("GET", path)))
        found += [c for child in children if (c := _ref_from_url(child.get("url")))]
        if len(children) < _PAGE_SIZE:
            return found
        page += 1


def _repair(target: tuple[Client, str], ref: IssueRef, moved: list[str]) -> bool:
    """Roll up below ref first, then report whether ref's tree has started."""
    api, _ = target
    issue = api.rest("GET", ref.path)
    closed = issue.get("state") == "closed"
    values = dict[str, str]() if closed else _read_field_values(api, ref)
    below = [_repair(target, child, moved) for child in _sub_issues(api, ref)]
    if any(below) and _roll_up(target, ref, issue, values):
        moved.append(ref.issue_id)
    return closed or values.get("Work status") in _STARTED_STATUSES or any(below)


def repair_roll_up(
    ref: IssueRef, *, client: Client | None = None, caller: str = "tbhbdev"
) -> list[str]:
    """Move each Ready Epic or Initiative in ref's tree that has started work.

    Walk ref and everything under it. An ancestor moves to In progress when a
    descendant is In progress, In review or closed. Return the ids moved.
    """
    api = _client(client, f"{ref.owner}/{ref.repo}", projects=True)
    moved: list[str] = []
    _repair((api, caller), ref, moved)
    return moved


check_text = _check_text
resolve_client = _client
