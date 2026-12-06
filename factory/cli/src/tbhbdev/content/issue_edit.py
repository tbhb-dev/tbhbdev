"""Patch selected fields and sections of an existing GitHub issue."""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
from urllib.parse import urlparse

from tbhbdev.content import issue_journal, issues
from tbhbdev.content.issue_client import Client, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content_model import (
    Json,
    Refused,
    render_issue_body,
    split_issue_record,
)
from tbhbdev.content_vet import WORK_VARIANTS, format_refusal, lint

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["IssueEdit", "edit_issue"]

_H2_HEADING = re.compile(r"^##[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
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
    spans: list[tuple[str, int, int]] = []
    lines, fence, name, start = prose.splitlines(), ("", 0), None, 0
    for idx, line in enumerate([*prose.splitlines(), "## \x00"]):
        if idx < len(lines) and (m := _FENCE.match(line)):
            mk = m.group(1)
            fence = (
                (mk[0], len(mk))
                if not fence[0]
                else (("", 0) if mk[0] == fence[0] and len(mk) >= fence[1] else fence)
            )
        elif not fence[0] and (h := _H2_HEADING.match(line)):
            if name is not None:
                spans.append((name, start, idx))
            name, start = h.group(1).strip(), idx + 1
    by_key = {k.strip().casefold(): (k.strip(), v) for k, v in sections.items()}
    matched: set[str] = set()
    for sec, s, e in reversed(spans):
        if (key := sec.casefold()) in by_key:
            matched.add(key)
            tail = [""] if e < len(lines) else []
            lines[s:e] = ["", by_key[key][1].strip("\r\n"), *tail]
    out = "\n".join(lines).rstrip("\r\n")
    for key, (sec_name, text) in by_key.items():
        if key not in matched:
            block = f"## {sec_name}\n\n{text.strip()}"
            out = f"{out}\n\n{block}" if out else block
    return f"{out}\n" if out else ""


def _issue_type(issue: Mapping[str, object]) -> str | None:
    t = issue.get("type")
    return t["name"] if isinstance(t, dict) and isinstance(t.get("name"), str) else None


def _validate_type_change(
    api: Client, current: Mapping[str, object], new_type: str, title: str, body: str
) -> None:
    kind, refusal = new_type.casefold(), ""
    parent_url, req = (
        current.get("parent_issue_url"),
        _REQUIRED_PARENT.get(kind),
    )
    if kind not in WORK_VARIANTS:
        refusal = f"unknown issue type: {new_type!r}"
    elif req and (not isinstance(parent_url, str) or not parent_url):
        refusal = f"{new_type} requires a parent of type {req}"
    elif isinstance(parent_url, str) and parent_url and (req or kind == "task"):
        ptype = _issue_type(api.rest("GET", urlparse(parent_url).path))
        if req and (ptype or "").casefold() != req.casefold():
            refusal = f"{new_type} requires a parent of type {req}, got {ptype!r}"
        elif kind == "task" and ptype in {"Initiative", "Epic", "Task"}:
            refusal = f"a Task cannot have a parent of type {ptype}"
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
    fields: Mapping[str, object] | None = None
    clear_fields: Sequence[str] = ()
    expected_version: int | None = None


def _build_edit_payload(current: Json, patch: IssueEdit) -> tuple[Json, str, str]:
    raw_body = str(current.get("body") or "")
    prose, existing = split_issue_record(raw_body)
    new_prose = _patch_sections(prose, patch.sections) if patch.sections else prose
    record: dict[str, object] = dict(existing or {})
    if patch.fields:
        record.update(patch.fields)
    cleared = any(record.pop(k, None) is not None for k in patch.clear_fields)
    new_body = raw_body
    if patch.sections or patch.fields or cleared:
        new_body = (
            render_issue_body(new_prose, record)
            if existing is not None or record
            else new_prose
        )
    cur_title = current.get("title") or ""
    lbls = list(patch.labels) if patch.labels is not None else None
    asgn = list(patch.assignees) if patch.assignees is not None else None
    candidates: tuple[tuple[str, object, object], ...] = (
        ("title", patch.title, cur_title),
        ("body", new_body if new_body != raw_body else None, raw_body),
        ("type", patch.issue_type, _issue_type(current)),
        ("labels", lbls, _item_names(current.get("labels"), "name")),
        ("assignees", asgn, _item_names(current.get("assignees"), "login")),
    )
    payload: Json = {k: v for k, v, cur in candidates if v is not None and v != cur}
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
    repo = f"{ref.owner}/{ref.repo}"
    api = issues.resolve_client(client, repo)
    current = api.rest("GET", ref.path)
    raw_ver = current.get("version")
    cur_ver = raw_ver if type(raw_ver) is int else 0
    if patch.expected_version is not None and cur_ver != patch.expected_version:
        msg = f"stale revision: expected {patch.expected_version}, got {cur_ver}"
        raise issue_journal.JournalConflict(msg)
    payload, eff_title, new_body = _build_edit_payload(current, patch)

    def validate(_pending: Sequence[str]) -> None:
        if patch.issue_type is not None:
            _validate_type_change(api, current, patch.issue_type, eff_title, new_body)
        texts = [
            (cast("str", payload[k]), f"issue {k}")
            for k in ("title", "body", "type")
            if k in payload
        ]
        for k, lbl in (("labels", "issue label"), ("assignees", "issue assignee")):
            texts.extend((x, lbl) for x in cast("list[str]", payload.get(k, ())))
        if texts:
            vis = _visibility(api, repo)
            for text, lbl in texts:
                issues.check_text(api, text, lbl, vis, repo=repo)

    out: Json = {
        "dry_run": dry_run,
        "issue": ref.issue_id,
        "changed_keys": sorted(payload),
    }
    if dry_run:
        validate(("edit_issue",))
        return {
            **out,
            "proposed_version": cur_ver + (1 if payload else 0),
            "payload": payload,
        }
    if not payload:
        return {**out, "version": cur_ver}
    with issue_journal.write_request(
        (ref,), "edit_issue", payload, ("edit_issue",), validate
    ) as st:
        journal, receipt = st or (None, None)
        if receipt is not None and not receipt.pending_steps:
            return {**out, "version": cur_ver}
        latest = api.rest("GET", ref.path)
        rev = ("version", "updated_at", "title", "body", "type", "labels", "assignees")
        if any(latest.get(k) != current.get(k) for k in rev):
            msg = f"stale revision for {ref.issue_id}: issue changed before write"
            raise issue_journal.JournalConflict(msg)
        updated = api.rest("PATCH", ref.path, payload)
        _audit(ref, "edit_issue", "pass", caller=caller)
        if journal is not None and receipt is not None:
            journal.advance(receipt, "edit_issue", ref.issue_id)
    raw_new = updated.get("version")
    return {
        **out,
        "version": raw_new if type(raw_new) is int else cur_ver + 1,
        "issue_data": updated,
    }
