"""Scan and audit GitHub issue and project writes."""

import re
import subprocess  # nosec B404
from contextlib import suppress
from dataclasses import dataclass
from html import unescape
from pathlib import Path
from typing import TYPE_CHECKING, cast
from urllib.parse import unquote
from uuid import uuid4

from tbhbdev import content_vet
from tbhbdev.content import issue_create, issue_journal, issue_relationships
from tbhbdev.content.issue_client import Client, GhClient, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content_model import Json, Refused, normalize
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request.tools import find_tool, root

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

type ProjectFields = Mapping[str, Json]

__all__ = [
    "ADD_ITEM",
    "SET_FIELD",
    "WORK_NOTE_KINDS",
    "Client",
    "GhClient",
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
    "link_sub_issue",
    "unlink_dependency",
    "unlink_sub_issue",
]

ADD_ITEM = issue_journal.ADD_ITEM
SET_FIELD = issue_journal.SET_FIELD
WORK_NOTE_KINDS = ("update", "evidence", "handoff", "blocker", "decision", "answer")

_WORK_NOTE = Path(__file__).resolve().parents[1] / "pm"
_COMMENTS = """query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      comments(first: 100, after: $cursor) {
        nodes { fullDatabaseId body }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}"""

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
    kind: str
    request_id: str
    corrects: int | None = None
    original_author: str | None = None
    original_time: datetime | None = None
    expected_revision: int | None = None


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
    if isinstance(text, WorkNote):
        return _append_work_note(ref, text, (api, caller), dry_run=dry_run)
    return _write_text(ref, (api, caller), text, None, dry_run=dry_run)


def _work_note_body(api: Client, ref: IssueRef, note: WorkNote) -> str:
    template = (_WORK_NOTE / "templates/work-note.txt").read_text(encoding="utf-8")
    text = template.replace("{{note}}", note.text.strip()).strip()
    draft = normalize(text, object="issue-comment", variant="work-note", metadata={})
    checked = content_vet.check(
        draft,
        content_vet.SCHEMAS,
        variant_schema=_WORK_NOTE / "schemas/issue-comment.work-note.cue",
        definition="#Variant",
    )
    if checked.refusals:
        message = "\n".join(map(content_vet.format_refusal, checked.refusals))
        raise Refused(message)

    reply = api.graphql("query { viewer { login } }", {})
    data = reply.get("data")
    viewer = data.get("viewer") if isinstance(data, dict) else None
    login = viewer.get("login") if isinstance(viewer, dict) else None
    if (
        reply.get("errors")
        or not isinstance(login, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]+(?:\[bot\])?", login)
    ):
        message = "cannot confirm the authenticated duty for the work note"
        raise Refused(message)

    lines = [f"Work note kind: {note.kind}", f"Authenticated duty: `{login}`"]
    if note.corrects is not None:
        link = f"https://github.com/{ref.owner}/{ref.repo}/issues/{ref.number}"
        lines.append(
            f"Corrects: [comment {note.corrects}]({link}#issuecomment-{note.corrects})"
        )
    if note.original_author is not None:
        author = " ".join(note.original_author.split())
        fence = "`" * (1 + max(map(len, re.findall(r"`+", author)), default=0))
        lines.append(f"Original author: {fence} {author} {fence}")
    if note.original_time is not None:
        if note.original_time.utcoffset() is None:
            message = "original time must include a UTC offset"
            raise Refused(message)
        time = note.original_time.isoformat().replace("+00:00", "Z")
        lines.append(f"Original time: {time}")
    return "\n".join(f"- {line}" for line in lines) + f"\n\n{text}"


def _recover_work_note(api: Client, ref: IssueRef, body: str, marker: str) -> int:
    variables: Json = {
        "owner": ref.owner,
        "name": ref.repo,
        "number": ref.number,
        "cursor": None,
    }
    seen: set[str] = set()
    found: int | None = None
    incomplete = "work note recovery could not read all issue comments"
    while True:
        reply = api.graphql(_COMMENTS, variables)
        data = reply.get("data")
        repo = data.get("repository") if isinstance(data, dict) else None
        issue = repo.get("issue") if isinstance(repo, dict) else None
        page = issue.get("comments") if isinstance(issue, dict) else None
        if reply.get("errors") or not isinstance(page, dict):
            raise RuntimeError(incomplete)
        nodes, info = page.get("nodes"), page.get("pageInfo")
        if not isinstance(nodes, list) or not isinstance(info, dict):
            raise TypeError(incomplete)
        for node in cast("list[object]", nodes):
            if not isinstance(node, dict) or not isinstance(
                text := node.get("body"), str
            ):
                raise TypeError(incomplete)
            if marker in text.splitlines():
                if text != body or found is not None:
                    message = "work note recovery found a conflicting marker"
                    raise Refused(message)
                found = int(str(node.get("fullDatabaseId")))
        match info:
            case {"hasNextPage": False}:
                break
            case {"hasNextPage": True, "endCursor": str(cursor)} if (
                cursor and cursor not in seen
            ):
                seen.add(cursor)
                variables["cursor"] = cursor
            case _:
                raise RuntimeError(incomplete)
    if found is None:
        message = "work note outcome is uncertain because its marker was not found"
        raise ValueError(message)
    return found


def _append_work_note(
    ref: IssueRef, note: WorkNote, context: tuple[Client, str], *, dry_run: bool
) -> Json:
    api, caller = context
    repo = f"{ref.owner}/{ref.repo}"
    body = _work_note_body(api, ref, note)

    def payload(opaque: str, *, check_correction: bool) -> tuple[Json, str]:
        marker = f"<!-- tbhbdev-note:{opaque} -->"
        text = f"{body}\n\n{marker}"
        _check_text(api, text, "issue comment", _visibility(api, repo), repo=repo)
        if check_correction and note.corrects is not None:
            previous = api.rest("GET", f"/repos/{repo}/issues/comments/{note.corrects}")
            if previous.get("issue_url") != f"https://api.github.com{ref.path}":
                message = "the corrected comment must belong to this issue"
                raise Refused(message)
        return {"body": text}, marker

    if dry_run:
        return payload(uuid4().hex, check_correction=True)[0]

    step = "add_comment"
    digest = issue_journal.request_digest(step, {"issue": ref.issue_id, "body": body})
    journal = issue_journal.IssueJournal()
    with (
        journal.request(note.request_id, expected_revision=note.expected_revision),
        journal.lock_ids([f"request:{note.request_id}", ref.issue_id]),
    ):
        existing = journal.receipt(note.request_id)
        with journal.reservation(digest, (step,), ref.issue_id) as receipt:
            if receipt.status == "completed":
                return {"id": receipt.data["comment_id"]}
            outgoing, marker = payload(
                receipt.opaque_marker, check_correction=existing is None
            )
        if existing is not None:
            number = _recover_work_note(api, ref, str(outgoing["body"]), marker)
        else:
            result = api.rest("POST", f"{ref.path}/comments", outgoing)
            number = result.get("id")
            if type(number) is not int or number <= 0:
                message = (
                    "work note outcome is uncertain: GitHub returned no comment ID"
                )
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
    if refusals := content_vet.check_close(draft):
        message = "\n".join(map(content_vet.format_refusal, refusals))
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
