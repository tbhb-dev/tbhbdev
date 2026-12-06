"""Pilot checks, UUID reservation, and post-create verification for issues."""

import hashlib
import os
import re
import tomllib
import uuid
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tbhbdev.content import issue_create, issue_journal
from tbhbdev.content.issue_client import SubprocessError
from tbhbdev.content_model import Refused, render_issue_body, split_issue_record

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from tbhbdev.content.issue_client import Client, IssueRef
    from tbhbdev.content_model import Json

    type ProjectFields = Mapping[str, Json]
    type CheckFns = tuple[Callable[..., str], Callable[..., None], Callable[..., None]]

_VAULT_ONLY_REPO = "tbhb-dev/tbhbdev"
_OPAQUE_MARKER_LINE = re.compile(r"\n*<!-- tbhbdev-issue:[0-9a-f]+ -->\s*\Z")


def _pilot_repos() -> list[str] | None:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    cfg = Path(base) / "tbhbdev" / "config.toml"
    if not cfg.is_file():
        return None
    sec = tomllib.loads(cfg.read_text(encoding="utf-8")).get("issues")
    p = sec.get("pilot") if isinstance(sec, dict) else None
    return [str(e) for e in cast("list[object]", p)] if isinstance(p, list) else None


def is_pilot_repo(repo: str) -> bool:
    """Return whether ``repo`` is enabled in ``[issues] pilot``."""
    return (pilot := _pilot_repos()) is not None and repo in pilot


def check_pilot(repo: str) -> None:
    """Refuse ``repo`` when it is outside a configured pilot or vault-only."""
    if (pilot := _pilot_repos()) is not None:
        if repo not in pilot:
            msg = f"repository {repo} is outside the configured pilot"
            raise Refused(msg)
    elif repo == _VAULT_ONLY_REPO:
        msg = f"{_VAULT_ONLY_REPO} uses the local vault as its issue tracker"
        raise Refused(msg)


def _has_names(d: dict[str, object], exp: dict[str, object], k: str, nk: str) -> bool:
    items = cast("list[object]", raw) if isinstance(raw := d.get(k), list) else ()
    names = {
        e if isinstance(e, str) else e.get(nk) if isinstance(e, dict) else None
        for e in items
    }
    return all(x in names for x in cast("list[str]", exp.get(k, [])))


def _lists_and_fields_ok(
    d: dict[str, object], rec: dict[str, object], exp: dict[str, object]
) -> bool:
    rf = d.get("fields") or rec.get("fields")
    af = rf if isinstance(rf, dict) else {}
    fields = cast("ProjectFields | None", exp.get("fields")) or {}
    return (
        _has_names(d, exp, "labels", "name")
        and _has_names(d, exp, "assignees", "login")
        and all(
            not isinstance(w := fv.get("text"), str) or af.get(fk) == w
            for fk, fv in fields.items()
        )
    )


def _verify_created_issue(
    api: Client,
    ref: IssueRef,
    exp: dict[str, object],
    rcpt: issue_journal.IssueReceipt,
) -> dict[str, object]:
    try:
        got = api.rest("GET", ref.path)
    except (OSError, RuntimeError, ValueError, SubprocessError) as exc:
        msg = f"cannot verify created issue {ref.issue_id}: {exc}"
        raise Refused(msg) from None
    d = got if isinstance(got, dict) else {}
    cb = raw_b if isinstance(raw_b := d.get("body"), str) else ""
    _, rec = split_issue_record(_OPAQUE_MARKER_LINE.sub("", cb))
    actual_rt = rt.get("name") if isinstance(rt := d.get("type"), dict) else rt
    if (
        f"<!-- tbhbdev-issue:{rcpt.opaque_marker} -->" not in cb
        or not isinstance(got, dict)
        or d.get("title") != exp["title"]
        or actual_rt != exp["type"]
        or not isinstance(rec, dict)
        or rec.get("id") != exp["uuid"]
        or not _lists_and_fields_ok(d, rec, exp)
    ):
        msg = f"returned issue {ref.issue_id} verification mismatch"
        raise Refused(msg)
    return d


def _reserve_uuid(journal: issue_journal.IssueJournal, req_id: str) -> str:
    upath = journal.root / f"uuid-{hashlib.sha256(req_id.encode()).hexdigest()}.txt"
    if upath.is_file():
        return upath.read_text(encoding="utf-8").strip()
    uid = str(uuid.uuid4())
    upath.write_text(uid + "\n", encoding="utf-8")
    return uid


def _verify_and_record(
    api: Client,
    state: tuple[issue_journal.IssueJournal, str],
    ref: IssueRef,
    exp: dict[str, object],
    out: dict[str, object],
) -> None:
    journal, req_id = state
    with journal.lock_ids([f"request:{req_id}"]):
        receipt = cast("issue_journal.IssueReceipt", journal.receipt(req_id))
        if "verify_issue" in receipt.pending_steps:
            try:
                created = _verify_created_issue(api, ref, exp, receipt)
            except Refused:
                out["receipt"] = asdict(receipt)
                raise
            raw_url = created.get("url")
            url = raw_url if isinstance(raw_url, str) else ""
            data = {"url": url} if url else None
            receipt = journal.advance(receipt, "verify_issue", ref.issue_id, data=data)
        else:
            url = str(receipt.data.get("url", ""))
        rec_dict = asdict(receipt)
        out["receipt"] = rec_dict
        out["item"] = {
            "number": ref.number,
            "url": url,
            "id": exp["uuid"],
            "receipt": rec_dict,
            "assignees": exp.get("assignees", []),
            **{k: exp[k] for k in ("title", "type", "labels")},
        }


def _checked_create(
    req: tuple[Client, str, str, str],
    payload: dict[str, object],
    proj: tuple[str | None, ProjectFields | None],
    opts: tuple[str | None, bool, dict[str, object] | None],
) -> IssueRef | Json:
    api, repo, body, caller = req
    project, fields = proj
    request_id, dry_run, receipt_out = opts
    out: dict[str, object] = {} if receipt_out is None else receipt_out
    with ExitStack() as stack:
        if (active := issue_journal.current_request.get()) is None:
            journal = issue_journal.IssueJournal()
            req_id = request_id or f"create-{uuid.uuid4()}"
            stack.enter_context(journal.request(req_id))
        else:
            journal, req_id = active.journal, active.request_id
        uid = _reserve_uuid(journal, req_id)
        flds = {
            k: v
            for k, d in (fields or {}).items()
            if isinstance(v := d.get("text"), str)
        }
        rec: Json = {"id": uid, **({"fields": flds} if flds else {})}
        payload["body"] = render_issue_body(body, rec)
        if dry_run:
            steps = issue_journal.project_steps(fields) if project else []
            ops = ["create_issue", *steps, "verify_issue"]
            return {"dry_run": True, "uuid": uid, "operations": ops, "issue": payload}
        ref = issue_create.create_issue(
            (api, repo, payload, caller), proj, extra_steps=("verify_issue",)
        )
        _verify_and_record(
            api,
            (journal, req_id),
            ref,
            {**payload, "uuid": uid, "fields": fields},
            out,
        )
        return ref


def run_create(
    req: tuple[Client, str, str, str],
    meta: tuple[str, str, list[str], list[str]],
    opts: tuple[ProjectFields | None, str | None, str | None, dict[str, object] | None],
    *,
    checks: CheckFns,
    flags: tuple[bool, bool],
) -> IssueRef | Json:
    """Validate inputs and dispatch checked or plain issue creation."""
    api, repo, body, caller = req
    title, issue_type, labels, assignees = meta
    fields, project, request_id, receipt_out = opts
    dry_run, verify = flags
    visibility_fn, check_text_fn, check_project_fn = checks
    visibility = visibility_fn(api, repo)
    field_vals = () if project else (fields or {}).values()
    for text, what in (
        (title, "issue title"),
        (body, "issue body"),
        (issue_type, "issue type"),
        *((x, "issue label") for x in labels),
        *((x, "issue assignee") for x in assignees),
        *((str(f.get("text", "")), "issue project field") for f in field_vals),
    ):
        check_text_fn(api, text, what, visibility, repo=repo)
    if project is not None and fields:
        check_project_fn(api, project, fields)
    payload: Json = {
        "title": title,
        "body": body,
        "type": issue_type,
        "labels": labels,
    }
    if assignees:
        payload["assignees"] = list(assignees)
    proj = (project, fields)
    if verify or request_id is not None:
        return _checked_create(req, payload, proj, (request_id, dry_run, receipt_out))
    if not dry_run:
        return issue_create.create_issue((api, repo, payload, caller), proj)
    if project is None:
        return payload
    pv = issue_journal.project_preview(project, "<created-issue-node-id>", fields)
    return {"issue": payload, "project": pv}
