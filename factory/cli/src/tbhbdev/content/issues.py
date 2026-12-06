"""Scan and audit GitHub issue and project writes."""

import re
import subprocess  # nosec B404
from contextlib import suppress
from dataclasses import dataclass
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
    "IssueEdit",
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
        x if isinstance(x, str) else cast("str", x[key])
        for x in cast("list[object]", items)
        if isinstance(x, str) or (isinstance(x, dict) and isinstance(x.get(key), str))
    ]


def _patch_sections(prose: str, sections: Mapping[str, str]) -> str:
    spans: list[tuple[str, int, int]] = []
    lines, fence, name, start = prose.splitlines(), ("", 0), None, 0
    for idx, line in enumerate(lines):
        if m := _FENCE.match(line):
            mk = m.group(1)
            if not fence[0]:
                fence = (mk[0], len(mk))
            elif mk[0] == fence[0] and len(mk) >= fence[1]:
                fence = ("", 0)
        elif not fence[0] and (h := _H2_HEADING.match(line)):
            if name is not None:
                spans.append((name, start, idx))
            name, start = h.group(1).strip(), idx + 1
    if name is not None:
        spans.append((name, start, len(lines)))
    by_key = {k.strip().casefold(): (k.strip(), v) for k, v in sections.items()}
    matched: set[str] = set()
    for sec, s, e in reversed(spans):
        if (key := sec.casefold()) in by_key:
            matched.add(key)
            lines[s:e] = [
                "",
                by_key[key][1].strip("\r\n"),
                *([""] if e < len(lines) else []),
            ]
    out = "\n".join(lines).rstrip("\r\n")
    for key, (sec_name, text) in by_key.items():
        if key not in matched:
            block = f"## {sec_name}\n\n{text.strip()}"
            out = f"{out}\n\n{block}" if out else block
    return f"{out}\n" if out else ""


def _issue_type(issue: Mapping[str, object]) -> str | None:
    t = issue.get("type")
    if isinstance(t, dict) and isinstance(name := t.get("name"), str):
        return name
    return None


def _validate_type_change(
    api: Client, current: Mapping[str, object], new_type: str, title: str, body: str
) -> None:
    if (kind := new_type.casefold()) not in WORK_VARIANTS:
        msg = f"unknown issue type: {new_type!r}"
        raise Refused(msg)
    parent_url, req = current.get("parent_issue_url"), _REQUIRED_PARENT.get(kind)
    if req and (not isinstance(parent_url, str) or not parent_url):
        msg = f"{new_type} requires a parent of type {req}"
        raise Refused(msg)
    if isinstance(parent_url, str) and parent_url and (req or kind == "task"):
        ptype = _issue_type(api.rest("GET", urlparse(parent_url).path))
        if req and (ptype or "").casefold() != req.casefold():
            msg = f"{new_type} requires a parent of type {req}, got {ptype!r}"
            raise Refused(msg)
        if kind == "task" and ptype in {"Initiative", "Epic", "Task"}:
            msg = f"a Task cannot have a parent of type {ptype}"
            raise Refused(msg)
    prose, _ = split_issue_record(body)
    if refusals := lint(f"# {title}\n\n{prose}", kind).refusals:
        raise Refused("\n".join(format_refusal(r) for r in refusals))


@dataclass(frozen=True)
class IssueEdit:
    """Selected fields and sections to patch on an existing issue."""

    title: str | None = None
    issue_type: str | None = None
    labels: Sequence[str] | None = None
    assignees: Sequence[str] | None = None
    sections: Mapping[str, str] | None = None
    fields: Mapping[str, object] | None = None
    clear_fields: Sequence[str] = ()
    expected_version: int | None = None


def _build_edit_payload(current: Json, patch: IssueEdit) -> tuple[Json, str, str]:
    raw_body = current.get("body") or ""
    if not isinstance(raw_body, str):
        msg = "invalid issue body"
        raise Refused(msg)
    prose, existing = split_issue_record(raw_body)
    new_prose = _patch_sections(prose, patch.sections) if patch.sections else prose
    record: dict[str, object] = dict(existing) if existing is not None else {}
    rec_changed = bool(patch.fields)
    if patch.fields:
        record.update(patch.fields)
    for key in patch.clear_fields:
        if key in record:
            del record[key]
            rec_changed = True
    new_body = (
        (
            render_issue_body(new_prose, record)
            if existing is not None or record
            else new_prose
        )
        if patch.sections or rec_changed
        else raw_body
    )
    payload: Json = {}
    cur_title = current.get("title") or ""
    if patch.title is not None and patch.title != cur_title:
        payload["title"] = patch.title
    if new_body != raw_body:
        payload["body"] = new_body
    if patch.issue_type is not None and patch.issue_type != _issue_type(current):
        payload["type"] = patch.issue_type
    if patch.labels is not None and list(patch.labels) != _item_names(
        current.get("labels"), "name"
    ):
        payload["labels"] = list(patch.labels)
    if patch.assignees is not None and list(patch.assignees) != _item_names(
        current.get("assignees"), "login"
    ):
        payload["assignees"] = list(patch.assignees)
    return payload, patch.title if patch.title is not None else str(cur_title), new_body


def edit_issue(
    ref: IssueRef,
    patch: IssueEdit,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json:
    """Patch selected fields and sections of a GitHub issue with revision checks."""
    repo, api = f"{ref.owner}/{ref.repo}", _client(client, f"{ref.owner}/{ref.repo}")
    current = api.rest("GET", ref.path)
    if not isinstance(current, dict):
        msg = f"invalid issue payload for {ref.issue_id}"
        raise Refused(msg)
    raw_ver = current.get("version")
    cur_ver = raw_ver if type(raw_ver) is int else 0
    if patch.expected_version is not None and cur_ver != patch.expected_version:
        msg = (
            f"stale revision for {ref.issue_id}: "
            f"expected {patch.expected_version}, got {cur_ver}"
        )
        raise issue_journal.JournalConflict(msg)
    payload, eff_title, new_body = _build_edit_payload(current, patch)

    def validate(pending: Sequence[str]) -> None:
        if "edit_issue" not in pending:
            return
        if patch.issue_type is not None:
            _validate_type_change(api, current, patch.issue_type, eff_title, new_body)
        texts = [
            (cast("str", payload[k]), lbl)
            for k, lbl in (
                ("title", "issue title"),
                ("body", "issue body"),
                ("type", "issue type"),
            )
            if k in payload
        ] + [
            (item, lbl)
            for k, lbl in (("labels", "issue label"), ("assignees", "issue assignee"))
            if k in payload
            for item in cast("list[str]", payload[k])
        ]
        if texts:
            vis = _visibility(api, repo)
            for text, lbl in texts:
                _check_text(api, text, lbl, vis, repo=repo)

    if dry_run:
        validate(("edit_issue",))
        return {
            "dry_run": True,
            "issue": ref.issue_id,
            "changed_keys": sorted(payload),
            "proposed_version": cur_ver + (1 if payload else 0),
            "payload": payload,
        }
    if not payload:
        return {
            "dry_run": False,
            "issue": ref.issue_id,
            "changed_keys": [],
            "version": cur_ver,
        }
    with issue_journal.write_request(
        (ref,), "edit_issue", payload, ("edit_issue",), validate
    ) as st:
        journal, receipt = st or (None, None)
        if receipt is not None and not receipt.pending_steps:
            return {
                "dry_run": False,
                "issue": ref.issue_id,
                "changed_keys": sorted(payload),
                "version": cur_ver,
            }
        latest = api.rest("GET", ref.path)
        rev_keys = (
            "version",
            "updated_at",
            "title",
            "body",
            "type",
            "labels",
            "assignees",
        )
        if not isinstance(latest, dict) or any(
            latest.get(k) != current.get(k) for k in rev_keys
        ):
            msg = f"stale revision for {ref.issue_id}: issue changed before write"
            raise issue_journal.JournalConflict(msg)
        updated = api.rest("PATCH", ref.path, payload)
        _audit(ref, "edit_issue", "pass", caller=caller)
        if journal is not None and receipt is not None:
            journal.advance(receipt, "edit_issue", ref.issue_id)
    new_ver = (
        updated["version"]
        if isinstance(updated, dict) and type(updated.get("version")) is int
        else cur_ver + 1
    )
    return {
        "dry_run": False,
        "issue": ref.issue_id,
        "changed_keys": sorted(payload),
        "version": new_ver,
        "issue_data": updated,
    }
