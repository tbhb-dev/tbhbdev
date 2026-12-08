"""Scan and audit GitHub issue and project writes."""

import re
import subprocess  # nosec B404
from contextlib import nullcontext, suppress
from datetime import UTC, date, datetime
from html import unescape
from pathlib import Path
from typing import TYPE_CHECKING, cast
from urllib.parse import unquote
from uuid import uuid4

from tbhbdev.content import (
    issue_create,
    issue_journal,
    issue_link_edges,
    issue_projects,
    issue_relationships,
    issue_roll_up,
    issue_transitions,
    issue_work_notes,
)
from tbhbdev.content.issue_client import Client, GitHubClient, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.issue_projects import ProjectFields
from tbhbdev.content.issue_transitions import OPEN_WORK_STATUSES, TransitionContext
from tbhbdev.content.issue_work_notes import WORK_NOTE_KINDS, WorkNote
from tbhbdev.content_decision_record import DECISION_TYPE, DecisionRecord
from tbhbdev.content_model import (
    Json,
    Refused,
    normalize,
    render_issue_body,
    split_issue_record,
)
from tbhbdev.content_vet import check, check_close, format_refusal
from tbhbdev.guard import secret_scan
from tbhbdev.support.git import git
from tbhbdev.support.resolve import resolve

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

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
    "Json",
    "ProjectFields",
    "Refused",
    "TransitionContext",
    "WorkNote",
    "add_comment",
    "add_to_project",
    "amend_decision",
    "close_issue",
    "create_issue",
    "expire_decision",
    "link_dependency",
    "link_sub_issue",
    "move_issue",
    "reopen_issue",
    "repair_roll_up",
    "roll_up_ancestors",
    "split_issue_record",
    "supersede_decision",
    "unlink_dependency",
    "unlink_sub_issue",
    "update_comment",
    "withdraw_decision",
]

ADD_ITEM = issue_journal.ADD_ITEM
SET_FIELD = issue_journal.SET_FIELD
Edge = issue_link_edges.Edge
EdgeKind = issue_link_edges.Kind

_VAULT_ONLY_REPO = "tbhb-dev/tbhbdev"
_REQUESTS_APP_TYPES = frozenset({"Decision", "Request"})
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
    try:
        code, top = git("rev-parse", "--show-toplevel")
        root = Path(top) if code == 0 else Path.cwd()
        secret_scan.scan(
            text,
            what,
            root=root,
            gitleaks=resolve("gitleaks", root, unwrapped=True),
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
    """Write and audit a duplicate relationship with the issues App."""
    api = _client(None, f"{issue.owner}/{issue.repo}")
    edge = issue_link_edges.write_duplicate(
        api, issue, target, remove=remove, dry_run=dry_run
    )
    if not dry_run:
        _audit(
            issue,
            "unlink_duplicate" if remove else "link_duplicate",
            caller="tbhbdev issue",
        )
    return edge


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

_ACTIVE_DECISION_STATUSES = frozenset({"active", "decided"})
_SUCCESSOR_DECISION_STATUSES = frozenset({"proposed", "decided", "active"})
_DECISION_STEPS: dict[bool, tuple[str, ...]] = {
    True: ("write_target", "write_successor", "add_note", "verify_pair"),
    False: ("write_target", "add_note"),
}
_DECISION_OPERATIONS: dict[str, tuple[bool, str | None, str | None, str | None]] = {
    "supersede": (True, "supersedes", "superseded_by", "superseded"),
    "amend": (True, "amends", "amended_by", None),
    "withdraw": (False, None, None, "revoked"),
    "expire": (False, None, None, "deprecated"),
}


def _parse_decision_issue(
    api: Client, ref: IssueRef
) -> tuple[Json, str, Json, DecisionRecord]:
    issue = api.rest("GET", ref.path)
    if "pull_request" in issue:
        msg = f"{ref.issue_id} is a pull request, not a Decision issue"
        raise Refused(msg)
    kind = issue.get("type")
    if isinstance(kind, dict) and kind.get("name") != DECISION_TYPE:
        msg = f"{ref.issue_id} is not a {DECISION_TYPE} issue"
        raise Refused(msg)
    prose, values = split_issue_record(str(issue.get("body") or ""))
    if values is None:
        msg = f"{ref.issue_id} has no decision record"
        raise Refused(msg)
    return issue, prose, dict(values), DecisionRecord.from_dict(values)


def _is_operator_ruling(record: DecisionRecord, values: Mapping[str, object]) -> bool:
    basis = values.get("authority_basis")
    if not isinstance(basis, dict):
        return False
    evidence, kind = basis.get("evidence"), basis.get("kind")
    if not isinstance(evidence, str) or evidence not in record.basis:
        return False
    return kind == "pre-authorization" or (
        kind == "operator-direct" and record.decided_by in {"tbhb", "@tbhb"}
    )


def _check_decision_cycle(
    api: Client,
    target_ref: IssueRef,
    target_rec: DecisionRecord,
    successor_rec: DecisionRecord,
) -> None:
    if successor_rec.id in (*target_rec.links.supersedes, *target_rec.links.amends) or (
        target_rec.id
        in (*successor_rec.links.superseded_by, *successor_rec.links.amended_by)
    ):
        msg = "the link would form a cycle"
        raise Refused(msg)
    seen, pending = (
        {target_rec.id},
        [*target_rec.links.supersedes, *target_rec.links.amends],
    )
    while pending:
        node_id = pending.pop()
        if node_id == successor_rec.id:
            msg = "the link would form a cycle"
            raise Refused(msg)
        if node_id in seen:
            continue
        seen.add(node_id)
        _, _, raw_num = node_id.partition(":")
        if raw_num.isdigit():
            with suppress(
                Refused, OSError, KeyError, ValueError, subprocess.SubprocessError
            ):
                _, _, _, rec = _parse_decision_issue(
                    api, IssueRef(target_ref.owner, target_ref.repo, int(raw_num))
                )
                pending.extend((*rec.links.supersedes, *rec.links.amends))


def _with_record_link(values: Json, direction: str, link_id: str) -> Json:
    links = dict(cast("Mapping[str, object]", values.get("links") or {}))
    existing = list(cast("Sequence[str]", links.get(direction) or ()))
    if link_id not in existing:
        existing.append(link_id)
    return {**values, "links": {**links, direction: existing}}


def _parse_effective_date(raw: str | None, decided: str) -> str:
    effective = raw or datetime.now(UTC).date().isoformat()
    try:
        eff_date = date.fromisoformat(effective)
    except ValueError as exc:
        msg = f"invalid effective date: {effective!r}"
        raise Refused(msg) from exc
    if eff_date < date.fromisoformat(decided):
        msg = f"effective date {effective} precedes ruling date {decided}"
        raise Refused(msg)
    return effective


def _decision_note(
    action: str,
    effective: str,
    reason: str,
    successor: tuple[IssueRef, DecisionRecord] | None,
    marker: str,
) -> str:
    verb = {
        "supersede": "Superseded",
        "amend": "Amended",
        "withdraw": "Withdrawn",
        "expire": "Expired",
    }[action]
    by = f" by {successor[0].issue_id} ({successor[1].id})" if successor else ""
    detail = f" Reason: {reason.strip()}" if reason.strip() else ""
    return (
        f"{verb}{by} effective {effective}.{detail}\n\n<!-- tbhbdev-note:{marker} -->"
    )


def _decision_body(
    prose: str,
    base: Json,
    link: tuple[str, str] | None,
    pending_list: Sequence[str] | None,
    extra: Mapping[str, object] | None = None,
) -> str:
    vals = _with_record_link(base, *link) if link else dict(base)
    if extra:
        vals.update(extra)
    if pending_list:
        vals["pending_steps"] = list(pending_list)
    else:
        vals.pop("pending_steps", None)
    return render_issue_body(prose, vals)


def _clear_pending(api: Client, ref: IssueRef, caller: str, action: str) -> None:
    _, prose, vals, _ = _parse_decision_issue(api, ref)
    if "pending_steps" in vals:
        api.rest("PATCH", ref.path, {"body": _decision_body(prose, vals, None, None)})
        _audit(ref, f"{action}_clear_pending", "pass", caller=caller)


def _validate_decision_pair(
    action: str,
    target: tuple[IssueRef, Client, Json, Json, DecisionRecord, str],
    successor: tuple[IssueRef, Client, Json, str, Json, DecisionRecord],
    s_link: tuple[str, str] | None,
    pending: Sequence[str],
) -> None:
    t_ref, t_api, t_issue, t_vals, t_rec, t_vis = target
    s_ref, s_api, s_issue, s_prose, s_vals, s_rec = successor
    if t_ref == s_ref or t_issue.get("id") == s_issue.get("id") or t_rec.id == s_rec.id:
        msg = f"{s_ref.issue_id} cannot {action} itself"
        raise Refused(msg)
    if "write_successor" in pending and (
        s_rec.status not in _SUCCESSOR_DECISION_STATUSES or s_vals.get("pending_steps")
    ):
        msg = f"successor {s_ref.issue_id} is inactive or has pending steps"
        raise Refused(msg)
    if "write_target" in pending:
        _check_decision_cycle(t_api, t_ref, t_rec, s_rec)
    if date.fromisoformat(s_rec.dates.decided) < date.fromisoformat(
        t_rec.dates.decided
    ):
        msg = (
            f"successor date {s_rec.dates.decided} precedes "
            f"ruling date {t_rec.dates.decided}"
        )
        raise Refused(msg)
    if _is_operator_ruling(t_rec, t_vals) and not _is_operator_ruling(s_rec, s_vals):
        msg = f"unauthorized {action} of operator ruling {t_ref.issue_id}"
        raise Refused(msg)
    s_repo = f"{s_ref.owner}/{s_ref.repo}"
    s_vis = (
        t_vis if s_repo == f"{t_ref.owner}/{t_ref.repo}" else _visibility(s_api, s_repo)
    )
    if t_vis == "PRIVATE" and s_vis != "PRIVATE":
        msg = f"a public successor cannot link to private ruling {t_ref.issue_id}"
        raise Refused(msg)
    _check_text(
        s_api,
        _decision_body(s_prose, s_vals, s_link, None),
        "issue body",
        s_vis,
        repo=s_repo,
    )


def _verify_decision_pair(
    apis: tuple[Client, Client],
    refs: tuple[IssueRef, IssueRef],
    ids: tuple[str, str],
    dirs: tuple[str, str],
    ops: tuple[str, str],
) -> None:
    t_api, s_api = apis
    target, successor = refs
    t_id, s_id = ids
    forward, inverse = dirs
    action, caller = ops
    _, _, _, latest_t = _parse_decision_issue(t_api, target)
    _, _, _, latest_s = _parse_decision_issue(s_api, successor)
    if s_id not in cast(
        "Sequence[str]", getattr(latest_t.links, inverse)
    ) or t_id not in cast("Sequence[str]", getattr(latest_s.links, forward)):
        msg = "decision link pair verification failed"
        raise Refused(msg)
    _clear_pending(t_api, target, caller, action)
    _clear_pending(s_api, successor, caller, action)
    _audit(target, f"{action}_verify", "pass", caller=caller)


def _advance_receipt(
    journal: issue_journal.IssueJournal | None,
    receipt: issue_journal.IssueReceipt | None,
    step: str,
    issue_id: str,
) -> issue_journal.IssueReceipt | None:
    return journal.advance(receipt, step, issue_id) if journal and receipt else receipt


def _step_add_note(
    target: IssueRef,
    target_api: Client,
    note_body: str,
    meta: tuple[str, str],
    receipt: issue_journal.IssueReceipt | None,
) -> None:
    action, caller = meta
    seen_note = (
        receipt
        and receipt.completed_steps
        and issue_work_notes.find_comment_by_marker(target_api, target, note_body)
    )
    if not seen_note:
        target_api.rest("POST", f"{target.path}/comments", {"body": note_body})
        _audit(target, f"{action}_note", "pass", caller=caller)


def _step_write_endpoint(
    ref: IssueRef,
    api: Client,
    body: str,
    step: tuple[str, str, str],
    journal_ctx: tuple[
        issue_journal.IssueJournal | None, issue_journal.IssueReceipt | None, str
    ],
) -> issue_journal.IssueReceipt | None:
    step_name, audit_verb, caller = step
    journal, receipt, target_id = journal_ctx
    api.rest("PATCH", ref.path, {"body": body})
    _audit(ref, audit_verb, "pass", caller=caller)
    return _advance_receipt(journal, receipt, step_name, target_id)


def _apply_pair_steps(
    target_ctx: tuple[IssueRef, Client],
    successor_ctx: tuple[
        IssueRef, Client, str, Json, tuple[str, str] | None, DecisionRecord
    ],
    ids: tuple[str, str | None, str | None, str, str],
    pending: Sequence[str],
    state: tuple[issue_journal.IssueJournal | None, issue_journal.IssueReceipt | None],
) -> issue_journal.IssueReceipt | None:
    target, target_api = target_ctx
    journal, receipt = state
    t_id, forward, inverse, action, caller = ids
    s_ref, s_api, s_prose, s_vals, s_link, s_rec = successor_ctx
    if "write_successor" in pending:
        rem = [s for s in pending if s not in ("write_target", "write_successor")]
        receipt = _step_write_endpoint(
            s_ref,
            s_api,
            _decision_body(s_prose, s_vals, s_link, rem),
            ("write_successor", f"{action}_successor", caller),
            (journal, receipt, target.issue_id),
        )
    if forward and inverse and "verify_pair" in pending:
        _verify_decision_pair(
            (target_api, s_api),
            (target, s_ref),
            (t_id, s_rec.id),
            (forward, inverse),
            (action, caller),
        )
        receipt = _advance_receipt(journal, receipt, "verify_pair", target.issue_id)
    return receipt


def _apply_endpoint_writes(
    target_ctx: tuple[IssueRef, Client, str, Json, tuple[str, str] | None, Json],
    successor_ctx: tuple[
        IssueRef, Client, str, Json, tuple[str, str] | None, DecisionRecord
    ]
    | None,
    pending: Sequence[str],
    meta: tuple[str, str],
    state: tuple[issue_journal.IssueJournal | None, issue_journal.IssueReceipt | None],
) -> issue_journal.IssueReceipt | None:
    target, target_api, t_prose, t_vals, t_link, t_extra = target_ctx
    action, caller = meta
    journal, receipt = state
    if "write_target" in pending:
        rem = [s for s in pending if s != "write_target"] if successor_ctx else None
        receipt = _step_write_endpoint(
            target,
            target_api,
            _decision_body(t_prose, t_vals, t_link, rem, t_extra),
            ("write_target", f"{action}_target", caller),
            (journal, receipt, target.issue_id),
        )
    if successor_ctx is not None and "write_successor" in pending:
        s_ref, s_api, s_prose, s_vals, s_link, _ = successor_ctx
        rem = [s for s in pending if s not in ("write_target", "write_successor")]
        receipt = _step_write_endpoint(
            s_ref,
            s_api,
            _decision_body(s_prose, s_vals, s_link, rem),
            ("write_successor", f"{action}_successor", caller),
            (journal, receipt, target.issue_id),
        )
    return receipt


def _apply_decision_steps(
    target_ctx: tuple[IssueRef, Client, str, Json, tuple[str, str] | None, Json],
    successor_ctx: tuple[
        IssueRef, Client, str, Json, tuple[str, str] | None, DecisionRecord
    ]
    | None,
    ids: tuple[str, str, str | None, str | None],
    meta: tuple[str, str, str, tuple[str, ...]],
    state: tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt] | None,
) -> None:
    target, target_api, _, _, _, _ = target_ctx
    t_id, effective, forward, inverse = ids
    action, reason, caller, steps = meta
    journal, receipt = state or (None, None)
    if receipt is not None and not receipt.pending_steps:
        return
    pending = receipt.pending_steps if receipt is not None else steps
    marker = receipt.opaque_marker if receipt is not None else uuid4().hex
    s_note = (successor_ctx[0], successor_ctx[5]) if successor_ctx else None
    note_body = _decision_note(action, effective, reason, s_note, marker)
    receipt = _apply_endpoint_writes(
        target_ctx, successor_ctx, pending, (action, caller), (journal, receipt)
    )
    if "add_note" in pending:
        _step_add_note(target, target_api, note_body, (action, caller), receipt)
        receipt = _advance_receipt(journal, receipt, "add_note", target.issue_id)
    if successor_ctx is not None:
        _apply_pair_steps(
            (target, target_api),
            successor_ctx,
            (t_id, forward, inverse, action, caller),
            ("verify_pair",) if "verify_pair" in pending else (),
            (journal, receipt),
        )


def _target_extra(
    target_status: str | None,
    t_vals: Json,
    effective: str,
    reason: str,
    *,
    paired: bool,
) -> Json:
    extra: Json = {}
    if target_status is not None:
        dates = dict(cast("Mapping[str, object]", t_vals.get("dates") or {}))
        extra.update(status=target_status, dates={**dates, "closed": effective})
    if not paired:
        extra.update(reason=reason.strip(), effective_date=effective)
    return extra


def _validate_decision_update(
    action: str,
    target_ctx: tuple[
        IssueRef, Client, Json, str, Json, DecisionRecord, tuple[str, str] | None, Json
    ],
    successor: tuple[IssueRef, Client, tuple[Json, str, Json, DecisionRecord]] | None,
    s_link: tuple[str, str] | None,
    meta: tuple[str, str, str, Sequence[str]],
) -> None:
    target, target_api, t_issue, t_prose, t_vals, t_rec, t_link, t_extra = target_ctx
    effective, reason, actor, pending = meta
    if "write_target" in pending and (
        t_rec.status not in _ACTIVE_DECISION_STATUSES or t_vals.get("pending_steps")
    ):
        msg = f"cannot {action} inactive or pending decision {target.issue_id}"
        raise Refused(msg)
    t_repo = f"{target.owner}/{target.repo}"
    t_vis = _visibility(target_api, t_repo)
    if successor is not None:
        s_ref, s_api, s_data = successor
        _validate_decision_pair(
            action,
            (target, target_api, t_issue, t_vals, t_rec, t_vis),
            (s_ref, s_api, *s_data),
            s_link,
            pending,
        )
    elif _is_operator_ruling(t_rec, t_vals) and actor not in {"tbhb", "@tbhb"}:
        msg = f"unauthorized {action} of operator ruling {target.issue_id}"
        raise Refused(msg)
    _check_text(
        target_api,
        _decision_body(t_prose, t_vals, t_link, None, t_extra),
        "issue body",
        t_vis,
        repo=t_repo,
    )
    s_note = (successor[0], successor[2][3]) if successor else None
    note = _decision_note(action, effective, reason, s_note, "dry-run")
    _check_text(target_api, note, "issue comment", t_vis, repo=t_repo)


def _decision_request_ctx(request_id: str | None) -> object:
    return (
        nullcontext()
        if issue_journal.current_request.get() is not None
        else issue_journal.IssueJournal().request(request_id or uuid4().hex)
    )


def _update_decision(  # noqa: PLR0913 -- Shared ruling mutation helper.
    action: str,
    target: IssueRef,
    successor: IssueRef | None,
    *,
    reason: str = "",
    effective_date: str | None = None,
    actor: str = "@tbhb",
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
    request_id: str | None = None,
) -> Json:
    paired, forward, inverse, target_status = _DECISION_OPERATIONS[action]
    if not paired and not reason.strip():
        msg = f"{action} requires a non-empty reason"
        raise Refused(msg)
    target_api = _client(client, f"{target.owner}/{target.repo}", app="requests")
    s_api = (
        _client(client, f"{successor.owner}/{successor.repo}", app="requests")
        if successor
        else None
    )
    t_issue, t_prose, t_vals, t_rec = _parse_decision_issue(target_api, target)
    s_data = (
        _parse_decision_issue(cast("Client", s_api), successor) if successor else None
    )
    effective = _parse_effective_date(effective_date, t_rec.dates.decided)
    t_extra = _target_extra(target_status, t_vals, effective, reason, paired=paired)
    t_link = (inverse, s_data[3].id) if inverse and s_data else None
    s_link = (forward, t_rec.id) if forward else None
    s_info = (
        (successor, cast("Client", s_api), s_data) if successor and s_data else None
    )
    steps = _DECISION_STEPS[paired]
    out: Json = {
        "dry_run": dry_run,
        "operation": action,
        "target": target.issue_id,
        "effective_date": effective,
        **({"successor": successor.issue_id} if successor else {}),
    }
    t_ctx = (target, target_api, t_issue, t_prose, t_vals, t_rec, t_link, t_extra)
    if dry_run:
        _validate_decision_update(
            action, t_ctx, s_info, s_link, (effective, reason, actor, steps)
        )
        return out
    refs = (target, successor) if successor else (target,)
    inputs: Json = {
        "op": action,
        "target": target.issue_id,
        "successor": successor.issue_id if successor else None,
        "effective_date": effective,
        "reason": reason,
    }
    s_ctx = (
        (successor, cast("Client", s_api), s_data[1], s_data[2], s_link, s_data[3])
        if successor and s_data
        else None
    )
    with (
        cast("nullcontext[None]", _decision_request_ctx(request_id)),
        issue_journal.write_request(
            refs,
            f"decision_{action}",
            inputs,
            steps,
            lambda p: _validate_decision_update(
                action, t_ctx, s_info, s_link, (effective, reason, actor, p)
            ),
        ) as state,
    ):
        _apply_decision_steps(
            (target, target_api, t_prose, t_vals, t_link, t_extra),
            s_ctx,
            (t_rec.id, effective, forward, inverse),
            (action, reason, caller, steps),
            state,
        )
    return out


def supersede_decision(  # noqa: PLR0913 -- Public decision interface.
    target: IssueRef,
    successor: IssueRef,
    *,
    reason: str = "",
    effective_date: str | None = None,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
    request_id: str | None = None,
) -> Json:
    """Replace an active Decision ruling with a successor Decision ruling."""
    return _update_decision(
        "supersede",
        target,
        successor,
        reason=reason,
        effective_date=effective_date,
        client=client,
        caller=caller,
        dry_run=dry_run,
        request_id=request_id,
    )


def amend_decision(  # noqa: PLR0913 -- Public decision interface.
    target: IssueRef,
    successor: IssueRef,
    *,
    reason: str = "",
    effective_date: str | None = None,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
    request_id: str | None = None,
) -> Json:
    """Amend an active Decision ruling while keeping the original active."""
    return _update_decision(
        "amend",
        target,
        successor,
        reason=reason,
        effective_date=effective_date,
        client=client,
        caller=caller,
        dry_run=dry_run,
        request_id=request_id,
    )


def withdraw_decision(  # noqa: PLR0913 -- Public decision interface.
    target: IssueRef,
    reason: str,
    *,
    effective_date: str | None = None,
    actor: str = "@tbhb",
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
    request_id: str | None = None,
) -> Json:
    """Withdraw an active Decision ruling, preserving reason and effective date."""
    return _update_decision(
        "withdraw",
        target,
        None,
        reason=reason,
        effective_date=effective_date,
        actor=actor,
        client=client,
        caller=caller,
        dry_run=dry_run,
        request_id=request_id,
    )


def expire_decision(  # noqa: PLR0913 -- Public decision interface.
    target: IssueRef,
    reason: str,
    *,
    effective_date: str | None = None,
    actor: str = "@tbhb",
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
    request_id: str | None = None,
) -> Json:
    """Expire an active Decision ruling, preserving reason and effective date."""
    return _update_decision(
        "expire",
        target,
        None,
        reason=reason,
        effective_date=effective_date,
        actor=actor,
        client=client,
        caller=caller,
        dry_run=dry_run,
        request_id=request_id,
    )
