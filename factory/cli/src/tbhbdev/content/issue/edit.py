"""Patch selected fields and sections of an existing GitHub issue."""

from dataclasses import asdict, dataclass
from io import StringIO
from itertools import islice, pairwise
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
_WORKFLOW_FIELDS = frozenset({"Work status", "Readiness", "Verification"})


def _item_names(items: object, key: str) -> list[str]:
    if not isinstance(items, list):
        return []
    return [
        x if isinstance(x, str) else cast("str", x[key])
        for x in cast("list[object]", items)
        if isinstance(x, str) or (isinstance(x, dict) and isinstance(x.get(key), str))
    ]


def _replace_preamble(prose: str, text: str) -> str:
    tokens = MarkdownIt("commonmark").parse(prose)
    first_section = next(
        (
            cast("list[int]", token.map)[0]
            for token in tokens
            if (token.type, token.tag, token.level) == ("heading_open", "h2", 0)
        ),
        None,
    )
    suffix = ""
    if first_section is not None:
        suffix = "".join(islice(StringIO(prose, newline=""), first_section, None))
    text = text.strip("\r\n")
    if not text.strip():
        return suffix
    return f"{text}\n\n{suffix}" if suffix else f"{text}\n"


def _patch_sections(
    prose: str, sections: Mapping[str, str], *, clear_preamble: bool = False
) -> str:
    if clear_preamble:
        prose = _replace_preamble(prose, "")
    if not sections:
        return prose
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
        if key not in by_key:
            continue
        matched.add(key)
        text = by_key[key][1].strip("\r\n")
        if not text.strip():
            del lines[start:end]
            continue
        lines[start + 1 : end] = ["", text, ""]
    blocks = ["\n".join(lines).rstrip("\r\n")]
    blocks.extend(
        f"## {name}\n\n{text.strip()}"
        for key, (name, text) in by_key.items()
        if key not in matched and text.strip()
    )
    body = "\n\n".join(filter(None, blocks))
    return f"{body}\n" if body else ""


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
    clear_preamble: bool = False
    fields: Mapping[str, str | float] | None = None
    clear_fields: Sequence[str] = ()
    expected_version: int | None = None


def _edited_body(raw_body: str, patch: IssueEdit) -> str:
    prose, existing = split_issue_record(raw_body)
    record = dict(existing or {})
    for key in patch.clear_fields:
        record.pop(key, None)
    record_changed = record != (existing or {})
    sections = dict(patch.sections or {})
    preamble = None
    for name in tuple(sections):
        if name.strip().casefold() == "preamble":
            preamble = sections.pop(name)
    new_prose = _patch_sections(
        prose, sections, clear_preamble=patch.clear_preamble and preamble is None
    )
    if preamble is not None:
        new_prose = _replace_preamble(new_prose, preamble)
    if not record_changed and new_prose == prose:
        return raw_body
    return render_issue_body(new_prose, record) if existing is not None else new_prose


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


def _validate_edit(
    api: Client,
    ref: IssueRef,
    patch: IssueEdit,
    plan: tuple[Json, Json, str, str, Mapping[str, str | float]],
    pending: Sequence[str],
) -> Json | None:
    current, payload, eff_title, new_body, fields = plan
    if patch.title is not None and not patch.title.strip():
        msg = "issue title must not be blank"
        raise Refused(msg)
    if blocked := sorted(name for name in fields if name in _WORKFLOW_FIELDS):
        names = ", ".join(blocked)
        msg = (
            f"cannot set workflow field(s) via issue edit: {names}; "
            "use issue check, issue verify, or issue transition"
        )
        raise Refused(msg)
    if patch.issue_type is not None:
        _validate_type_change(api, current, patch.issue_type, eff_title, new_body)
    if "edit_issue" in pending:
        _scan_edit(
            api, f"{ref.owner}/{ref.repo}", payload, prose_edited=bool(patch.sections)
        )
    if "set_org_fields" in pending:
        return org_fields.preview_org_fields(
            ref, fields, client=api, issue_type=patch.issue_type
        )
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
        if payload:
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

    def validate(pending: Sequence[str]) -> Json | None:
        active = issue_journal.current_request.get()
        resuming = active is not None and active.journal.receipt(active.request_id)
        if not resuming and patch.expected_version not in (None, cur_ver):
            msg = f"stale revision: expected {patch.expected_version}, got {cur_ver}"
            raise issue_journal.JournalConflict(msg)
        return _validate_edit(api, ref, patch, plan, pending)

    if dry_run:
        org_preview = validate(steps)
        preview_extra: Json = (
            {"org_fields": org_preview} if org_preview is not None else {}
        )
        return {
            **out,
            "proposed_version": cur_ver + int(bool(steps)),
            "payload": payload,
            **preview_extra,
        }

    def _check(pending: Sequence[str]) -> None:
        validate(pending)

    inputs: dict[str, object] = {
        **asdict(patch),
        "sections": list((patch.sections or {}).items()),
    }
    with issue_journal.write_request((ref,), "edit_issue", inputs, steps, _check) as st:
        if not (st[1].pending_steps if st is not None else steps):
            return {**out, "version": cur_ver}
        updated = _apply_edit(ref, (api, caller), (payload, fields, steps), st, current)
    version = _version(updated, cur_ver + 1) if payload else cur_ver + 1
    return {**out, "version": version, "issue_data": updated, **org_extra}
