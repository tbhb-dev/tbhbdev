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


def _lists_and_fields_ok(
    d: dict[str, object], rec: object, exp: dict[str, object]
) -> bool:
    rf = d.get("fields") or (rec.get("fields") if isinstance(rec, dict) else None)
    af = rf if isinstance(rf, dict) else {}
    fields = cast("ProjectFields | None", exp.get("fields")) or {}
    for k, nk in (("labels", "name"), ("assignees", "login")):
        raw = d.get(k)
        names = {
            e if isinstance(e, str) else e.get(nk) if isinstance(e, dict) else None
            for e in (cast("list[object]", raw) if isinstance(raw, list) else ())
        }
        if not all(x in names for x in cast("list[str]", exp.get(k, []))):
            return False
    return all(
        not isinstance(w := fv.get("text"), str) or af.get(fk) == w
        for fk, fv in fields.items()
    )


def _verify_created_issue(
    api: Client,
    ref: IssueRef,
    exp: dict[str, object],
    rcpt: issue_journal.IssueReceipt,
) -> dict[str, object]:
    got = api.rest("GET", ref.path)
    d = got if isinstance(got, dict) else {}
    cb = raw_b if isinstance(raw_b := d.get("body"), str) else ""
    _, rec = split_issue_record(_OPAQUE_MARKER_LINE.sub("", cb))
    rt = d.get("type")
    marker = f"<!-- tbhbdev-issue:{rcpt.opaque_marker} -->"
    actual_rt = rt.get("name") if isinstance(rt, dict) else rt
    if (
        marker not in cb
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


def run_create(  # noqa: PLR0913 -- Internal helper for issues.create_issue.
    req: tuple[Client, str, str, str],
    meta: tuple[str, str, list[str], list[str]],
    opts: tuple[ProjectFields | None, str | None, str | None],
    *,
    checks: CheckFns,
    flags: tuple[bool, bool],
    receipt_out: dict[str, object] | None,
) -> IssueRef | Json:
    """Validate inputs and dispatch checked or plain issue creation."""
    api, repo, body, caller = req
    title, issue_type, labels, assignees = meta
    fields, project, request_id = opts
    dry_run, verify = flags
    visibility_fn, check_text_fn, check_project_fn = checks
    visibility = visibility_fn(api, repo)
    for text, what in (
        (title, "issue title"),
        (body, "issue body"),
        (issue_type, "issue type"),
        *((x, "issue label") for x in labels),
        *((x, "issue assignee") for x in assignees),
        *(
            (str(f.get("text", "")), "issue project field")
            for f in (fields or {}).values()
            if project is None
        ),
    ):
        check_text_fn(api, text, what, visibility, repo=repo)
    if project is not None and fields:
        check_project_fn(api, project, fields)
    payload: Json = {
        "title": title,
        "body": body,
        "type": issue_type,
        "labels": labels,
        **({"assignees": assignees} if assignees else {}),
    }
    if not (verify or request_id is not None):
        if dry_run:
            if project is not None:
                pv = issue_journal.project_preview(
                    project, "<created-issue-node-id>", fields
                )
                return {"issue": payload, "project": pv}
            return payload
        return issue_create.create_issue(
            (api, repo, payload, caller), (project, fields)
        )
    out = receipt_out if receipt_out is not None else {}
    with ExitStack() as stack:
        if (active := issue_journal.current_request.get()) is None:
            journal = issue_journal.IssueJournal()
            req_id = request_id or f"create-{uuid.uuid4()}"
            stack.enter_context(journal.request(req_id))
        else:
            journal, req_id = active.journal, active.request_id
        upath = journal.root / f"uuid-{hashlib.sha256(req_id.encode()).hexdigest()}.txt"
        if upath.is_file():
            uid = upath.read_text(encoding="utf-8").strip()
        else:
            uid = str(uuid.uuid4())
            upath.write_text(uid + "\n", encoding="utf-8")
        flds = {
            k: v
            for k, vd in (fields or {}).items()
            if isinstance(v := vd.get("text"), str)
        }
        rec: Json = {"id": uid, **({"fields": flds} if flds else {})}
        payload["body"] = render_issue_body(body, rec)
        if dry_run:
            steps = issue_journal.project_steps(fields) if project else []
            ops = ["create_issue", *steps, "verify_issue"]
            return {"dry_run": True, "uuid": uid, "operations": ops, "issue": payload}
        ref = issue_create.create_issue((api, repo, payload, caller), (project, fields))
        receipt = cast("issue_journal.IssueReceipt", journal.receipt(req_id))
        try:
            created = _verify_created_issue(
                api, ref, {**payload, "uuid": uid, "fields": fields}, receipt
            )
        except Refused:
            out["receipt"] = {
                **asdict(receipt),
                "status": "pending",
                "pending_steps": [*receipt.pending_steps, "verify_issue"],
            }
            raise
        out["receipt"] = (rec_dict := asdict(receipt))
        out["item"] = {
            "number": ref.number,
            "url": created.get("url", ""),
            "id": uid,
            "receipt": rec_dict,
            "assignees": payload.get("assignees", []),
            **{k: payload[k] for k in ("title", "type", "labels")},
        }
        return ref
