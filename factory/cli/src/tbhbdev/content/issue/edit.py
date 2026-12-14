"""Patch selected fields and sections of an existing GitHub issue."""

from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING, cast
from urllib.parse import urlparse

from markdown_it import MarkdownIt

from tbhbdev.content import issues, org_fields
from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue_client import Client, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.model import Refused, render_issue_body, split_issue_record
from tbhbdev.content.vet import WORK_VARIANTS, format_refusal, lint
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["IssueEdit", "edit_issue"]

_REQUIRED_PARENT = {"feature": "Epic", "epic": "Initiative", "research": "Epic"}


def _item_names(items: object, key: str) -> list[str]:
    if not isinstance(items, list):
        return []
    return [
        x if isinstance(x, str) else cast("str", x[key])
        for x in cast("list[object]", items)
        if isinstance(x, str) or (isinstance(x, dict) and isinstance(x.get(key), str))
    ]


def _patch_sections(prose: str, sections: Mapping[str, str]) -> str:
    lines = prose.splitlines()
    tokens = MarkdownIt("commonmark").parse(prose)
    headings = [
        (cast("list[int]", token.map)[0], tokens[index + 1].content.casefold())
        for index, token in enumerate(tokens)
        if (token.type, token.markup, token.level) == ("heading_open", "##", 0)
    ]
    headings.append((len(lines), ""))
    by_key = {
        name.strip().casefold(): (name.strip(), text) for name, text in sections.items()
    }
    matched: set[str] = set()
    for (start, key), (end, _) in reversed(list(pairwise(headings))):
        if key in by_key:
            matched.add(key)
            text = by_key[key][1].strip("\r\n")
            if not text.strip():
                del lines[start:end]
            else:
                lines[start + 1 : end] = [
                    "",
                    text,
                    *([""] if end < len(lines) else []),
                ]
    blocks = ["\n".join(lines).rstrip("\r\n")]
    blocks.extend(
        f"## {name}\n\n{text.strip()}"
        for key, (name, text) in by_key.items()
        if key not in matched and text.strip()
    )
    return "\n\n".join(filter(None, blocks)) + "\n"


def _issue_type(issue: Mapping[str, object]) -> str | None:
    t = issue.get("type")
    return t["name"] if isinstance(t, dict) and isinstance(t.get("name"), str) else None


def _parent_refusal(api: Client, parent_url: object, new_type: str) -> str:
    kind = new_type.casefold()
    required = _REQUIRED_PARENT.get(kind)
    if not isinstance(parent_url, str) or not parent_url:
        return f"{new_type} requires a parent of type {required}" if required else ""
    if not required and kind != "task":
        return ""
    parent_type = _issue_type(api.rest("GET", urlparse(parent_url).path))
    if required and (parent_type or "").casefold() != required.casefold():
        return f"{new_type} requires a parent of type {required}, got {parent_type!r}"
    if kind == "task" and parent_type in {"Initiative", "Epic", "Task"}:
        return f"a Task cannot have a parent of type {parent_type}"
    return ""


def _validate_type_change(
    api: Client, current: Json, new_type: str, title: str, body: str
) -> None:
    kind = new_type.casefold()
    if kind not in WORK_VARIANTS:
        refusal = f"unknown issue type: {new_type!r}"
        raise Refused(refusal)
    refusal = _parent_refusal(api, current.get("parent_issue_url"), new_type)
    if refusal:
        raise Refused(refusal)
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
    fields: Mapping[str, str | float] | None = None
    clear_fields: Sequence[str] = ()
    expected_version: int | None = None


def _edited_body(raw_body: str, patch: IssueEdit) -> str:
    prose, existing = split_issue_record(raw_body)
    record = dict(existing or {})
    for key in patch.clear_fields:
        record.pop(key, None)
    if not (patch.sections or record != (existing or {})):
        return raw_body
    if patch.sections:
        prose = _patch_sections(prose, patch.sections)
    return render_issue_body(prose, record) if existing is not None else prose


def _build_edit_payload(current: Json, patch: IssueEdit) -> tuple[Json, str, str]:
    raw_body = str(current.get("body") or "")
    new_body = _edited_body(raw_body, patch)
    cur_title = current.get("title") or ""
    lbls = list(patch.labels) if patch.labels is not None else None
    asgn = list(patch.assignees) if patch.assignees is not None else None
    candidates = (
        ("title", patch.title, cur_title),
        ("body", new_body, raw_body),
        ("type", patch.issue_type, _issue_type(current)),
        ("labels", lbls, _item_names(current.get("labels"), "name")),
        ("assignees", asgn, _item_names(current.get("assignees"), "login")),
    )
    payload: Json = {k: v for k, v, cur in candidates if v is not None and v != cur}
    return payload, patch.title if patch.title is not None else str(cur_title), new_body


def _scan_edit(api: Client, repo: str, payload: Json, *, prose_edited: bool) -> None:
    # Only pass "issue body" when prose sections changed; clear-field edits rewrite
    # the trailing record fence and must still scan for secrets and private paths
    # without running Vale on unchanged issue prose.
    body_label = "issue body" if prose_edited else "issue record"
    texts = [
        (cast("str", payload[key]), body_label if key == "body" else f"issue {key}")
        for key in ("title", "body", "type")
        if key in payload
    ]
    for key, label in (("labels", "issue label"), ("assignees", "issue assignee")):
        texts.extend((text, label) for text in cast("list[str]", payload.get(key, ())))
    if texts:
        visibility = _visibility(api, repo)
        for text, label in texts:
            issues.check_text(api, text, label, visibility, repo=repo)


def _revision(issue: Json) -> tuple[object, ...]:
    keys = ("version", "updated_at", "title", "body", "type", "labels", "assignees")
    return tuple(issue.get(key) for key in keys)


def _version(issue: Json, default: int) -> int:
    raw_ver = issue.get("version")
    return raw_ver if type(raw_ver) is int else default


def _check_org_fields(
    api: Client,
    ref: IssueRef,
    current: Json,
    issue_type: str | None,
    fields: dict[str, str | float],
) -> Json:
    readiness = fields.get("Readiness")
    downgrade = readiness is not None and readiness != "Ready"
    if "Work status" not in fields and not downgrade:
        return org_fields.preview_org_fields(ref, fields, client=api)
    existing = org_fields.read_org_fields(ref, client=api)
    if (
        downgrade
        and "Work status" not in fields
        and existing.get("Work status") == org_fields.OrgFieldValue("Todo")
    ):
        fields["Work status"] = "Backlog"
    if "Work status" in fields:
        merged: dict[str, org_fields.OrgFieldValue] = {
            **existing,
            **{
                k: org_fields.OrgFieldValue(v)
                for k, v in fields.items()
                if not (k == "Readiness" and v == "Ready")
            },
        }
        target_issue = (
            {**current, "type": {"name": issue_type}}
            if issue_type is not None
            else current
        )
        org_fields.check_work_status_gates(
            api, ref, str(fields["Work status"]), issue=target_issue, current=merged
        )
    return org_fields.preview_org_fields(ref, fields, client=api)


def _validate_edit(
    api: Client,
    ref: IssueRef,
    patch: IssueEdit,
    plan: tuple[Json, Json, str, str, dict[str, str | float]],
    pending: Sequence[str],
) -> Json | None:
    current, payload, eff_title, new_body, fields = plan
    if patch.issue_type is not None:
        _validate_type_change(api, current, patch.issue_type, eff_title, new_body)
    if "edit_issue" in pending:
        _scan_edit(
            api, f"{ref.owner}/{ref.repo}", payload, prose_edited=bool(patch.sections)
        )
    if "set_org_fields" in pending:
        return _check_org_fields(api, ref, current, patch.issue_type, fields)
    return None


def _apply_edit(
    ref: IssueRef,
    ops: tuple[Client, str],
    writes: tuple[Json, Mapping[str, str | float], tuple[str, ...]],
    state: tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt] | None,
    current: Json,
) -> Json:
    api, caller = ops
    payload, fields, steps = writes
    latest = api.rest("GET", ref.path)
    if _revision(latest) != _revision(current):
        msg = f"stale revision for {ref.issue_id}: issue changed before write"
        raise issue_journal.JournalConflict(msg)
    pending = state[1].pending_steps if state is not None else steps
    updated = latest
    if "edit_issue" in pending:
        updated = api.rest("PATCH", ref.path, payload)
        _audit(ref, "edit_issue", "pass", caller=caller)
        if state is not None:
            state = (state[0], state[0].advance(state[1], "edit_issue", ref.issue_id))
    if "set_org_fields" in pending:
        org_fields.set_org_fields(ref, fields, client=api, caller=caller)
        if state is not None:
            state[0].advance(state[1], "set_org_fields", ref.issue_id)
    return updated


def edit_issue(
    ref: IssueRef,
    patch: IssueEdit,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json:
    """Patch selected fields and sections of a GitHub issue with revision checks."""
    fields: dict[str, str | float] = dict(patch.fields or {})
    api = issues.resolve_client(
        client, f"{ref.owner}/{ref.repo}", projects=bool(fields)
    )
    current = api.rest("GET", ref.path)
    cur_ver = _version(current, 0)
    if patch.expected_version is not None and cur_ver != patch.expected_version:
        msg = f"stale revision: expected {patch.expected_version}, got {cur_ver}"
        raise issue_journal.JournalConflict(msg)
    payload, eff_title, new_body = _build_edit_payload(current, patch)
    steps = tuple(
        step
        for step, active in (("edit_issue", payload), ("set_org_fields", fields))
        if active
    )
    org_extra: Json = {"org_fields": fields} if fields else {}
    out: Json = {
        "dry_run": dry_run,
        "issue": ref.issue_id,
        "changed_keys": sorted((*payload, *org_extra)),
    }
    plan = (current, payload, eff_title, new_body, fields)
    if dry_run:
        org_preview = _validate_edit(api, ref, patch, plan, steps)
        preview_extra: Json = (
            {"org_fields": org_preview} if org_preview is not None else {}
        )
        return {
            **out,
            "proposed_version": cur_ver + int(bool(steps)),
            "payload": payload,
            **preview_extra,
        }
    if not steps:
        return {**out, "version": cur_ver}

    def _check(pending: Sequence[str]) -> None:
        _validate_edit(api, ref, patch, plan, pending)

    with issue_journal.write_request(
        (ref,), "edit_issue", {**payload, **org_extra}, steps, _check
    ) as st:
        if st is not None and not st[1].pending_steps:
            return {**out, "version": cur_ver}
        updated = _apply_edit(ref, (api, caller), (payload, fields, steps), st, current)
    version = _version(updated, cur_ver + 1) if payload else cur_ver + 1
    return {**out, "version": version, "issue_data": updated, **org_extra}
