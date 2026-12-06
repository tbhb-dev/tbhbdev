"""Scan and audit GitHub issue and project writes."""

import json
import re
import subprocess  # nosec B404
from contextlib import suppress
from dataclasses import dataclass
from html import escape, unescape
from pathlib import Path
from typing import TYPE_CHECKING, cast
from urllib.parse import unquote
from uuid import uuid4

from tbhbdev.content import issue_create, issue_journal, issue_relationships
from tbhbdev.content.issue_client import Client, GhClient, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content_model import (
    Json,
    Refused,
    normalize,
    render_issue_body,
    split_issue_record,
)
from tbhbdev.content_vet import SCHEMAS, check, check_close, format_refusal
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request.tools import find_tool, root

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type ProjectFields = Mapping[str, Json]

__all__ = [
    "ADD_ITEM",
    "SET_FIELD",
    "WORK_NOTE_KINDS",
    "Client",
    "GhClient",
    "IssueLink",
    "IssueRef",
    "Json",
    "ProjectFields",
    "Refused",
    "WorkNote",
    "add_comment",
    "add_to_project",
    "close_issue",
    "create_issue",
    "link_dependency",
    "link_issue",
    "link_sub_issue",
    "unlink_dependency",
    "unlink_sub_issue",
]

ADD_ITEM = issue_journal.ADD_ITEM
SET_FIELD = issue_journal.SET_FIELD
WORK_NOTE_KINDS = ("update", "evidence", "handoff", "blocker", "decision", "answer")

_WORK_NOTE = Path(__file__).resolve().parents[1] / "pm"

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
        _check_project_fields(api, project, fields)
    payload: Json = {
        "title": title,
        "body": body,
        "type": issue_type,
        "labels": labels,
    }
    if dry_run:
        if project is not None:
            return {
                "issue": payload,
                "project": issue_journal.project_preview(
                    project, "<created-issue-node-id>", fields
                ),
            }
        return payload
    return issue_create.create_issue((api, repo, payload, caller), (project, fields))


@dataclass(frozen=True)
class WorkNote:
    """An append request and the attribution supplied for its source."""

    text: str
    kind: str | None
    corrects: int | None
    original: tuple[str | None, str | None]
    request: tuple[str, int | None]


def _work_note_body(api: Client, ref: IssueRef, note: WorkNote) -> str:
    template = (_WORK_NOTE / "templates/work-note.txt").read_text(encoding="utf-8")
    text = template.replace("{{note}}", note.text.strip()).strip()
    draft = normalize(text, object="issue-comment", variant="work-note", metadata={})
    schema = _WORK_NOTE / "schemas/issue-comment.work-note.cue"
    checked = check(draft, SCHEMAS, variant_schema=schema, definition="#Variant")
    if checked.refusals:
        message = "\n".join(map(format_refusal, checked.refusals))
        raise Refused(message)

    reply = api.graphql("query { viewer { login } }", {})
    viewers = cast("dict[str, Json]", reply.get("data") or {})
    login = viewers.get("viewer", {}).get("login")
    if not isinstance(login, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]+(?:\[bot\])?", login
    ):
        message = "cannot confirm the authenticated duty for the work note"
        raise Refused(message)

    kind = note.kind or "update"
    lines = [f"Work note kind: {kind}", f"Authenticated duty: `{login}`"]
    if note.corrects is not None:
        link = f"https://github.com/{ref.owner}/{ref.repo}/issues/{ref.number}"
        lines.append(
            f"Corrects: [comment {note.corrects}]({link}#issuecomment-{note.corrects})"
        )
    for label, value in zip(("author", "time"), note.original, strict=True):
        if value is not None:
            source = escape(" ".join(value.split()), quote=False)
            lines.append(f"Original {label}: <code>{source}</code>")
    return "\n".join(f"- {line}" for line in lines) + f"\n\n{text}"


def _recover_work_note(api: Client, ref: IssueRef, marked_body: object) -> Json:
    page_size = 100
    page = 1
    while True:
        path = f"{ref.path}/comments?per_page={page_size}&page={page}"
        response: object = api.rest("GET", path)
        if not isinstance(response, list):
            message = "work note recovery could not read issue comments"
            raise TypeError(message)
        for comment in cast("list[Json]", response):
            if comment.get("body") == marked_body:
                return comment
        if len(response) < page_size:
            message = "work note outcome is uncertain because its marker was not found"
            raise RuntimeError(message)
        page += 1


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
    note = text
    body = _work_note_body(api, ref, note)

    def payload(opaque: str, *, check_correction: bool) -> Json:
        text = f"{body}\n\n<!-- tbhbdev-note:{opaque} -->"
        _check_text(api, text, "issue comment", _visibility(api, repo), repo=repo)
        if check_correction and note.corrects is not None:
            previous = api.rest("GET", f"/repos/{repo}/issues/comments/{note.corrects}")
            if previous.get("issue_url") != f"https://api.github.com{ref.path}":
                message = "the corrected comment must belong to this issue"
                raise Refused(message)
        return {"body": text}

    if dry_run:
        return payload(uuid4().hex, check_correction=True)

    step = "add_comment"
    digest = issue_journal.request_digest(step, {"issue": ref.issue_id, "body": body})
    journal = issue_journal.IssueJournal()
    request_id, revision = note.request
    with (
        journal.request(request_id, expected_revision=revision),
        journal.lock_ids([f"request:{request_id}", ref.issue_id]),
    ):
        existing = journal.receipt(request_id)
        with journal.reservation(digest, (step,), ref.issue_id) as receipt:
            if receipt.status == "completed":
                return {"id": receipt.data["comment_id"]}
            outgoing = payload(receipt.opaque_marker, check_correction=existing is None)
        if existing is None:
            result = api.rest("POST", f"{ref.path}/comments", outgoing)
        else:
            result = _recover_work_note(api, ref, outgoing["body"])
        number = result.get("id")
        if type(number) is not int or number <= 0:
            message = "work note outcome is uncertain: GitHub returned no comment ID"
            raise ValueError(message)
        _audit(ref, step, "pass", caller=caller)
        journal.advance(receipt, step, ref.issue_id, data={"comment_id": number})
        return {"id": number}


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
    return _write_text(ref, (api, caller), comment, state_reason, dry_run=dry_run)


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


@dataclass(frozen=True)
class IssueLink:
    """An edge from the issue being edited to a specific endpoint."""

    relation: str
    target: IssueRef
    remove: bool = False
    versions: tuple[str | None, str | None] = (None, None)


_API_ISSUE = re.compile(
    r"https://api\.github\.com(/repos/[\w.-]+/[\w.-]+/issues/[1-9][0-9]*)"
)
_BLOCKED_BY = "/dependencies/blocked_by"
_SUB_ISSUES = "/sub_issues"
_REQUIRED_PARENT = {"Epic": "Initiative", "Feature": "Epic"}
_MAX_DEPTH = 8
_MAX_CHILDREN = 100


def _edge_path(url: object) -> str:
    if isinstance(url, str) and (match := _API_ISSUE.fullmatch(url)):
        return match[1].casefold()
    msg = "cannot read relationship endpoint"
    raise Refused(msg)


def _revision(issue: Json) -> object:
    return issue.get("version", issue.get("updated_at"))


def _link_endpoint(api: Client, path: str, expected: str | None = None) -> Json:
    try:
        issue = api.rest("GET", path)
    except subprocess.CalledProcessError as exc:
        msg = f"cannot read relationship endpoint {path}"
        raise Refused(msg) from exc
    identifier = issue.get("id")
    if type(identifier) is not int or identifier <= 0 or "pull_request" in issue:
        msg = f"invalid relationship endpoint {path}"
        raise Refused(msg)
    if expected is not None and str(_revision(issue)) != expected:
        msg = f"version mismatch for {path} (expected {expected})"
        raise Refused(msg)
    return issue


def _edge_rows(api: Client, path: str) -> list[Json]:
    rows: list[Json] = []
    page_size = 100
    page = 1
    while True:
        batch: object = api.rest("GET", f"{path}?per_page={page_size}&page={page}")
        if not isinstance(batch, list) or any(
            not isinstance(row, dict) or type(row.get("id")) is not int
            for row in cast("list[object]", batch)
        ):
            msg = f"cannot verify relationships at {path}"
            raise Refused(msg)
        rows.extend(cast("list[Json]", batch))
        if len(batch) < page_size:
            return rows
        page += 1


def _walk_edges(api: Client, start: str, end: str, suffix: str, depth: int = 0) -> None:
    pending = [(start, depth)]
    seen: set[str] = set()
    while pending:
        path, level = pending.pop()
        if path == end:
            msg = "relationship would create a cycle"
            raise Refused(msg)
        if suffix == _SUB_ISSUES and level > _MAX_DEPTH:
            msg = f"hierarchy would exceed {_MAX_DEPTH} levels of sub-issues"
            raise Refused(msg)
        if path not in seen:
            seen.add(path)
            pending.extend(
                (_edge_path(row.get("url")), level + 1)
                for row in _edge_rows(api, path + suffix)
            )


def _check_parent(
    api: Client, source: IssueRef, target: IssueRef, child: Json, parent: Json
) -> None:
    if source.owner.casefold() != target.owner.casefold():
        msg = "parent and child must have the same repository owner"
        raise Refused(msg)
    child_type, parent_type = child.get("type"), parent.get("type")
    kind = str(child_type.get("name")) if isinstance(child_type, dict) else ""
    parent_kind = parent_type.get("name") if isinstance(parent_type, dict) else None
    if (required := _REQUIRED_PARENT.get(kind)) and parent_kind != required:
        msg = f"{kind} requires a parent of type {required}"
        raise Refused(msg)
    if child.get("parent_issue_url"):
        msg = f"{source.issue_id} already has a parent"
        raise Refused(msg)
    if len(_edge_rows(api, target.path + _SUB_ISSUES)) >= _MAX_CHILDREN:
        msg = f"{target.issue_id} already has {_MAX_CHILDREN} sub-issues"
        raise Refused(msg)
    depth = 1
    seen = {source.path.casefold(), target.path.casefold()}
    while url := parent.get("parent_issue_url"):
        path = _edge_path(url)
        if path in seen:
            msg = "hierarchy would create a cycle"
            raise Refused(msg)
        seen.add(path)
        parent = _link_endpoint(api, path)
        depth += 1
    _walk_edges(api, source.path.casefold(), target.path.casefold(), _SUB_ISSUES, depth)


def _native_link(
    context: tuple[Client, str],
    ref: IssueRef,
    link: IssueLink,
    endpoints: tuple[Json, Json],
    *,
    dry_run: bool,
) -> Json:
    api, caller = context
    source, target = endpoints
    other = link.target
    hierarchy = link.relation == "parent"
    first, second = (other, ref) if hierarchy else (ref, other)
    path = first.path + (_SUB_ISSUES if hierarchy else _BLOCKED_BY)
    identifier = (source if hierarchy else target)["id"]
    present = any(row["id"] == identifier for row in _edge_rows(api, path))
    desired = not link.remove
    if desired and not present:
        if hierarchy:
            _check_parent(api, ref, other, source, target)
        else:
            _walk_edges(api, other.path.casefold(), ref.path.casefold(), _BLOCKED_BY)
    if present != desired:
        add, remove = (
            (link_sub_issue, unlink_sub_issue)
            if hierarchy
            else (link_dependency, unlink_dependency)
        )
        write = remove if link.remove else add
        try:
            write(first, second, client=api, caller=caller, dry_run=dry_run)
        except json.JSONDecodeError as exc:
            # gh returns an empty body for a successful DELETE.
            if not link.remove or exc.doc.strip():
                raise
            _audit(first, write.__name__, caller=caller)
    if dry_run:
        return {"sub_issue_id" if hierarchy else "issue_id": identifier}
    present = any(row["id"] == identifier for row in _edge_rows(api, path))
    if hierarchy:
        parent = _link_endpoint(api, ref.path).get("parent_issue_url")
        inverse = bool(parent and _edge_path(parent) == other.path.casefold())
    else:
        inverse = any(
            row["id"] == source["id"]
            for row in _edge_rows(api, other.path + "/dependencies/blocking")
        )
    if present != desired or inverse != desired:
        msg = "GitHub did not confirm both directions of the relationship"
        raise Refused(msg)
    return {"inverse": "child" if hierarchy else "blocking"}


def _record_link(
    context: tuple[Client, str],
    ref: IssueRef,
    link: IssueLink,
    source: Json,
    *,
    dry_run: bool,
) -> None:
    api, caller = context
    body, existing = split_issue_record(str(source.get("body") or ""))
    record = dict(existing or {})
    address = link.target.issue_id
    if link.relation == "duplicate-of":
        if not link.remove:
            record["duplicate-of"] = address
        elif record.get("duplicate-of") == address:
            del record["duplicate-of"]
    else:
        values = cast("list[object]", record.get("prerequisites", []))
        if not isinstance(values, list) or any(
            not isinstance(value, str) for value in values
        ):
            msg = "invalid issue prerequisite list"
            raise Refused(msg)
        current = cast("list[str]", values)
        if link.remove and address in current:
            record["prerequisites"] = [value for value in current if value != address]
        elif not link.remove and address not in current:
            record["prerequisites"] = [*current, address]
    if record == (existing or {}):
        return
    updated = render_issue_body(body, record)
    repo = f"{ref.owner}/{ref.repo}"
    _check_text(
        api, updated, "issue relationship record", _visibility(api, repo), repo=repo
    )
    if not dry_run:
        latest = _link_endpoint(api, ref.path)
        if latest.get("body") != source.get("body") or _revision(latest) != _revision(
            source
        ):
            msg = "issue changed before the relationship write"
            raise Refused(msg)
        api.rest("PATCH", ref.path, {"body": updated})
        _audit(ref, "link_issue", "pass", caller=caller)
        saved = _link_endpoint(api, ref.path)
        _, verified = split_issue_record(str(saved.get("body") or ""))
        if verified != record:
            msg = "GitHub did not confirm the issue relationship record"
            raise Refused(msg)


def link_issue(
    ref: IssueRef,
    link: IssueLink,
    *,
    caller: str = "tbhbdev issue",
    dry_run: bool = False,
) -> Json:
    """Apply a directed relationship and verify it from GitHub."""
    other = link.target
    if ref.path.casefold() == other.path.casefold() and link.relation != "prerequisite":
        msg = "an issue cannot link to itself"
        raise Refused(msg)
    repo, other_repo = f"{ref.owner}/{ref.repo}", f"{other.owner}/{other.repo}"
    # Configure for the repository that owns the native write.
    api = _client(None, other_repo if link.relation == "parent" else repo)
    target_path = other.path
    if link.relation == "prerequisite":
        target_path = f"/repos/{other_repo}/pulls/{other.number}"
    source, target = (
        _link_endpoint(api, path, version)
        for path, version in zip((ref.path, target_path), link.versions, strict=True)
    )
    if link.relation == "prerequisite" and type(target.get("merged")) is not bool:
        msg = "cannot confirm pull request merge status"
        raise Refused(msg)
    source_visibility = _visibility(api, repo)
    target_visibility = (
        source_visibility if repo == other_repo else _visibility(api, other_repo)
    )
    restricted = target_visibility != "PUBLIC"
    if link.relation != "parent" and source_visibility == "PUBLIC" and restricted:
        msg = "a public issue cannot expose a restricted relationship endpoint"
        raise Refused(msg)
    result: Json = {
        "issue": ref.issue_id,
        "target": other.issue_id,
        "relation": link.relation,
        "present": not link.remove,
        "verified": not dry_run,
    }
    if link.relation in {"parent", "blocked-by"}:
        result.update(
            _native_link((api, caller), ref, link, (source, target), dry_run=dry_run)
        )
    else:
        _record_link((api, caller), ref, link, source, dry_run=dry_run)
        if link.relation == "prerequisite":
            result["satisfied"] = target.get("merged") is True
    return result


_PROJECT_VISIBILITY = """query($project: ID!) {
  node(id: $project) { ... on ProjectV2 { id public } }
}"""


def _check_project_fields(api: Client, project: str, fields: ProjectFields) -> None:
    response = api.graphql(_PROJECT_VISIBILITY, {"project": project})
    data = response.get("data")
    node = data.get("node") if isinstance(data, dict) else None
    record = node if isinstance(node, dict) else {}
    public = record.get("public")
    if record.get("id") != project or not isinstance(public, bool):
        message = "cannot confirm issue project visibility"
        raise Refused(message)
    visibility = "PUBLIC" if public else "PRIVATE"
    for field in fields.values():
        if isinstance(value := field.get("text"), str):
            _check_text(api, value, "issue project field", visibility)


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

    def validate(_pending: Sequence[str]) -> None:
        if fields:
            _check_project_fields(api, project, fields)

    steps = issue_journal.project_steps(fields)
    if dry_run:
        validate(steps)
        issue = api.rest("GET", ref.path)
        return issue_journal.project_preview(project, issue["node_id"], fields)
    inputs: Json = {"project": project, "fields": dict(fields or {})}
    with issue_journal.write_request(
        (ref,), "add_to_project", inputs, steps, validate
    ) as state:
        issue_journal.write_project(ref, project, fields, (api, caller, _audit), state)
    return None


check_text = _check_text
resolve_client = _client
