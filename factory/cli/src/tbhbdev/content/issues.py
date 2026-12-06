"""Scan and audit GitHub issue and project writes."""

import re
import subprocess  # nosec B404
from contextlib import suppress
from html import unescape
from typing import TYPE_CHECKING, cast
from urllib.parse import unquote, urlparse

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
from tbhbdev.content_vet import WORK_VARIANTS, check_close, format_refusal, lint
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request.tools import find_tool, root

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type ProjectFields = Mapping[str, Json]

__all__ = [
    "ADD_ITEM",
    "SET_FIELD",
    "Client",
    "GhClient",
    "IssueRef",
    "Json",
    "ProjectFields",
    "Refused",
    "add_comment",
    "add_to_project",
    "close_issue",
    "create_issue",
    "edit_issue",
    "link_dependency",
    "link_sub_issue",
    "unlink_dependency",
    "unlink_sub_issue",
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
_H2_HEADING = re.compile(r"^##[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_REQUIRED_PARENT = {"feature": "Epic", "epic": "Initiative", "research": "Epic"}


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


def add_comment(
    ref: IssueRef,
    text: str,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    api = _client(client, f"{ref.owner}/{ref.repo}")
    return _write_text(ref, (api, caller), text, None, dry_run=dry_run)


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
        message = "\n".join(format_refusal(refusal) for refusal in refusals)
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


def _item_names(items: object, key: str) -> list[str]:
    if not isinstance(items, list):
        return []
    return [
        item if isinstance(item, str) else cast("str", item[key])
        for item in cast("list[object]", items)
        if isinstance(item, str)
        or (isinstance(item, dict) and isinstance(item.get(key), str))
    ]


def _patch_sections(prose: str, sections: Mapping[str, str]) -> str:
    """Replace named H2 sections in Markdown prose, appending any missing ones."""
    lines = prose.splitlines()
    spans: list[tuple[str, int, int]] = []
    fence_char, fence_len, current_name, content_start = "", 0, None, 0
    for idx, line in enumerate(lines):
        if fence := _FENCE.match(line):
            marker = fence.group(1)
            if not fence_char:
                fence_char, fence_len = marker[0], len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                fence_char, fence_len = "", 0
            continue
        if not fence_char and (heading := _H2_HEADING.match(line)):
            if current_name is not None:
                spans.append((current_name, content_start, idx))
            current_name, content_start = heading.group(1).strip(), idx + 1
    if current_name is not None:
        spans.append((current_name, content_start, len(lines)))

    by_key = {k.strip().casefold(): (k.strip(), v) for k, v in sections.items()}
    matched: set[str] = set()
    for name, start, end in reversed(spans):
        key = name.casefold()
        if key not in by_key:
            continue
        matched.add(key)
        replacement = ["", by_key[key][1].strip("\r\n")]
        if end < len(lines):
            replacement.append("")
        lines[start:end] = replacement

    result = "\n".join(lines).rstrip("\r\n")
    for key, (name, new_text) in by_key.items():
        if key not in matched:
            block = f"## {name}\n\n{new_text.strip()}"
            result = f"{result}\n\n{block}" if result else block
    return f"{result}\n" if result else ""


def _issue_type(issue: Mapping[str, object]) -> str | None:
    issue_type = issue.get("type")
    name = issue_type.get("name") if isinstance(issue_type, dict) else None
    return name if isinstance(name, str) else None


def _validate_type_change(
    api: Client, current: Mapping[str, object], new_type: str, title: str, body: str
) -> None:
    kind = new_type.casefold()
    if kind not in WORK_VARIANTS:
        msg = f"unknown issue type: {new_type!r}"
        raise Refused(msg)
    parent_url = current.get("parent_issue_url")
    required = _REQUIRED_PARENT.get(kind)
    if required is not None and (not isinstance(parent_url, str) or not parent_url):
        msg = f"{new_type} requires a parent of type {required}"
        raise Refused(msg)
    if isinstance(parent_url, str) and parent_url and (required or kind == "task"):
        parent_type = _issue_type(api.rest("GET", urlparse(parent_url).path))
        if required and (parent_type or "").casefold() != required.casefold():
            msg = (
                f"{new_type} requires a parent of type {required}, got {parent_type!r}"
            )
            raise Refused(msg)
        if kind == "task" and parent_type in {"Initiative", "Epic", "Task"}:
            msg = f"a Task cannot have a parent of type {parent_type}"
            raise Refused(msg)
    prose, _ = split_issue_record(body)
    result = lint(f"# {title}\n\n{prose}", kind)
    if result.refusals:
        raise Refused("\n".join(format_refusal(r) for r in result.refusals))


def _issue_version(issue: Mapping[str, object]) -> int:
    version = issue.get("version")
    return version if type(version) is int else 0


def _source_revision(issue: Mapping[str, object]) -> tuple[object, ...]:
    return tuple(
        issue.get(k)
        for k in (
            "version",
            "updated_at",
            "title",
            "body",
            "type",
            "labels",
            "assignees",
        )
    )


def _build_edit_payload(  # noqa: PLR0913 -- Internal builder for edit_issue.
    current: Json,
    *,
    title: str | None,
    issue_type: str | None,
    labels: Sequence[str] | None,
    assignees: Sequence[str] | None,
    sections: Mapping[str, str] | None,
    fields: Mapping[str, object] | None,
    clear_fields: Sequence[str],
) -> tuple[Json, str, str]:
    raw_body = current.get("body") or ""
    if not isinstance(raw_body, str):
        msg = "invalid issue body"
        raise Refused(msg)
    prose, existing_record = split_issue_record(raw_body)
    new_prose = _patch_sections(prose, sections) if sections else prose
    record: dict[str, object] = (
        dict(existing_record) if existing_record is not None else {}
    )
    record_changed = bool(fields)
    if fields:
        record.update(fields)
    for key in clear_fields:
        if key in record:
            del record[key]
            record_changed = True
    if sections or record_changed:
        new_body = (
            render_issue_body(new_prose, record)
            if existing_record is not None or record
            else new_prose
        )
    else:
        new_body = raw_body

    payload: Json = {}
    current_title = current.get("title") or ""
    if title is not None and title != current_title:
        payload["title"] = title
    effective_title = title if title is not None else str(current_title)
    if new_body != raw_body:
        payload["body"] = new_body
    if issue_type is not None and issue_type != _issue_type(current):
        payload["type"] = issue_type
    if labels is not None and list(labels) != _item_names(
        current.get("labels"), "name"
    ):
        payload["labels"] = list(labels)
    if assignees is not None and list(assignees) != _item_names(
        current.get("assignees"), "login"
    ):
        payload["assignees"] = list(assignees)
    return payload, effective_title, new_body


def edit_issue(  # noqa: PLR0913 -- Public plugin interface.
    ref: IssueRef,
    *,
    title: str | None = None,
    issue_type: str | None = None,
    labels: Sequence[str] | None = None,
    assignees: Sequence[str] | None = None,
    sections: Mapping[str, str] | None = None,
    fields: Mapping[str, object] | None = None,
    clear_fields: Sequence[str] = (),
    expected_version: int | None = None,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json:
    """Patch selected fields and sections of a GitHub issue with revision checks."""
    repo = f"{ref.owner}/{ref.repo}"
    api = _client(client, repo)
    current = api.rest("GET", ref.path)
    if not isinstance(current, dict):
        msg = f"invalid issue payload for {ref.issue_id}"
        raise Refused(msg)
    current_version = _issue_version(current)
    if expected_version is not None and current_version != expected_version:
        msg = (
            f"stale revision for {ref.issue_id}: "
            f"expected {expected_version}, got {current_version}"
        )
        raise issue_journal.JournalConflict(msg)

    payload, effective_title, new_body = _build_edit_payload(
        current,
        title=title,
        issue_type=issue_type,
        labels=labels,
        assignees=assignees,
        sections=sections,
        fields=fields,
        clear_fields=clear_fields,
    )

    def validate(pending: Sequence[str]) -> None:
        if "edit_issue" not in pending:
            return
        if issue_type is not None:
            _validate_type_change(api, current, issue_type, effective_title, new_body)
        texts = [
            (cast("str", payload[k]), label)
            for k, label in (
                ("title", "issue title"),
                ("body", "issue body"),
                ("type", "issue type"),
            )
            if k in payload
        ] + [
            (item, label)
            for k, label in (("labels", "issue label"), ("assignees", "issue assignee"))
            if k in payload
            for item in cast("list[str]", payload[k])
        ]
        if texts:
            vis = _visibility(api, repo)
            for text, label in texts:
                _check_text(api, text, label, vis, repo=repo)

    if dry_run:
        validate(("edit_issue",))
        return {
            "dry_run": True,
            "issue": ref.issue_id,
            "changed_keys": sorted(payload),
            "proposed_version": current_version + (1 if payload else 0),
            "payload": payload,
        }
    if not payload:
        return {
            "dry_run": False,
            "issue": ref.issue_id,
            "changed_keys": [],
            "version": current_version,
        }
    with issue_journal.write_request(
        (ref,), "edit_issue", payload, ("edit_issue",), validate
    ) as state:
        journal, receipt = state or (None, None)
        if receipt is not None and not receipt.pending_steps:
            return {
                "dry_run": False,
                "issue": ref.issue_id,
                "changed_keys": sorted(payload),
                "version": current_version,
            }
        latest = api.rest("GET", ref.path)
        if not isinstance(latest, dict) or _source_revision(latest) != _source_revision(
            current
        ):
            msg = f"stale revision for {ref.issue_id}: issue changed before write"
            raise issue_journal.JournalConflict(msg)
        updated = api.rest("PATCH", ref.path, payload)
        _audit(ref, "edit_issue", "pass", caller=caller)
        if journal is not None and receipt is not None:
            journal.advance(receipt, "edit_issue", ref.issue_id)
    new_version = (
        _issue_version(updated)
        if isinstance(updated, dict) and type(updated.get("version")) is int
        else current_version + 1
    )
    return {
        "dry_run": False,
        "issue": ref.issue_id,
        "changed_keys": sorted(payload),
        "version": new_version,
        "issue_data": updated,
    }
