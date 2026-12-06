"""Pilot checks, UUID reservation, and post-create verification for issues."""

import hashlib
import os
import re
import tomllib
import uuid
from contextlib import ExitStack
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, cast

from tbhbdev.content import issue_create, issue_journal
from tbhbdev.content_model import Refused, render_issue_body, split_issue_record

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tbhbdev.content.issue_client import Client, IssueRef
    from tbhbdev.content_model import Json

    type ProjectFields = Mapping[str, Json]

_VAULT_ONLY_REPO = "tbhb-dev/tbhbdev"
_OPAQUE_MARKER_LINE = re.compile(r"\n*<!-- tbhbdev-issue:[0-9a-f]+ -->\s*\Z")


def _refuse(message: str) -> NoReturn:
    raise Refused(message)


def _pilot_repos() -> list[str] | None:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    cfg = Path(base) / "tbhbdev" / "config.toml"
    if not cfg.is_file():
        return None
    sec = tomllib.loads(cfg.read_text(encoding="utf-8")).get("issues")
    pilot = sec.get("pilot") if isinstance(sec, dict) else None
    return (
        [str(e) for e in cast("list[object]", pilot)]
        if isinstance(pilot, list)
        else None
    )


def is_pilot_repo(repo: str) -> bool:
    """Return whether ``repo`` is enabled in ``[issues] pilot``."""
    return (pilot := _pilot_repos()) is not None and repo in pilot


def check_pilot(repo: str) -> None:
    """Refuse ``repo`` when it is outside a configured pilot or vault-only."""
    if (pilot := _pilot_repos()) is not None:
        if repo not in pilot:
            _refuse(f"repository {repo} is outside the configured pilot")
    elif repo == _VAULT_ONLY_REPO:
        _refuse(f"{_VAULT_ONLY_REPO} uses the local vault as its issue tracker")


def _reserve_uuid(journal: issue_journal.IssueJournal, request_id: str) -> str:
    path = journal.root / f"uuid-{hashlib.sha256(request_id.encode()).hexdigest()}.txt"
    if path.is_file():
        return path.read_text(encoding="utf-8").strip()
    reserved = str(uuid.uuid4())
    path.write_text(reserved + "\n", encoding="utf-8")
    return reserved


def _extract_names(raw: object, key: str) -> set[str]:
    items = cast("list[object]", raw) if isinstance(raw, list) else []
    return {
        v
        for e in items
        if isinstance(
            v := e
            if isinstance(e, str)
            else e.get(key)
            if isinstance(e, dict)
            else None,
            str,
        )
    }


def _verify_created_issue(
    api: Client,
    ref: IssueRef,
    expected: dict[str, object],
    receipt: issue_journal.IssueReceipt | None,
) -> dict[str, object]:
    created = api.rest("GET", ref.path)
    raw_b = created.get("body") if isinstance(created, dict) else None
    cb = raw_b if isinstance(raw_b, str) else ""
    _, rec = split_issue_record(_OPAQUE_MARKER_LINE.sub("", cb))
    rt = created.get("type") if isinstance(created, dict) else None
    rf = (created.get("fields") if isinstance(created, dict) else None) or (
        rec.get("fields") if isinstance(rec, dict) else None
    )
    af = (
        {str(k): str(v) for k, v in cast("dict[object, object]", rf).items()}
        if isinstance(rf, dict)
        else {}
    )
    fields = cast("ProjectFields | None", expected.get("fields")) or {}
    marker = f"<!-- tbhbdev-issue:{receipt.opaque_marker} -->" if receipt else ""
    actual_rt = rt.get("name") if isinstance(rt, dict) else rt
    bad = (
        (receipt and marker not in cb)
        or not isinstance(created, dict)
        or not isinstance(rec, dict)
        or rec.get("id") != expected["uuid"]
        or created.get("title") != expected["title"]
        or actual_rt != expected["type"]
        or any(
            x not in _extract_names(created.get(k), nk)
            for k, nk in (("labels", "name"), ("assignees", "login"))
            for x in cast("list[str]", expected.get(k, []))
        )
        or any(
            isinstance(w := fv.get("text"), str) and af.get(fk) != w
            for fk, fv in fields.items()
        )
    )
    if bad:
        _refuse(f"returned issue {ref.issue_id} verification mismatch")
    return cast("dict[str, object]", created)


def checked_create(
    req: tuple[Client, str, Json, str],
    opts: tuple[ProjectFields | None, str | None, str | None],
    *,
    dry_run: bool,
    receipt_out: dict[str, object] | None,
) -> IssueRef | Json:
    """Create an issue with UUID reservation, dry-run preview, and verification."""
    api, _, payload, _ = req
    fields, project, request_id = opts
    out = receipt_out if receipt_out is not None else {}
    with ExitStack() as stack:
        if (active := issue_journal.current_request.get()) is None:
            journal = issue_journal.IssueJournal()
            req_id = request_id or f"create-{uuid.uuid4()}"
            stack.enter_context(journal.request(req_id))
        else:
            journal, req_id = active.journal, active.request_id
        uid = _reserve_uuid(journal, req_id)
        rec: Json = {"id": uid}
        if fields:
            rec["fields"] = {
                k: v
                for k, v_d in fields.items()
                if isinstance(v := v_d.get("text"), str)
            }
        payload["body"] = render_issue_body(cast("str", payload["body"]), rec)
        if dry_run:
            steps = issue_journal.project_steps(fields) if project else []
            return {
                "dry_run": True,
                "uuid": uid,
                "operations": ["create_issue", *steps, "verify_issue"],
                "issue": payload,
            }
        ref = issue_create.create_issue(req, (project, fields))
        receipt = journal.receipt(req_id)
        try:
            created = _verify_created_issue(
                api, ref, {**payload, "uuid": uid, "fields": fields}, receipt
            )
        except Refused:
            if receipt is not None:
                p = (*receipt.pending_steps, "verify_issue")
                out["receipt"] = asdict(
                    replace(receipt, status="pending", pending_steps=p)
                )
            raise
        rec_dict = asdict(receipt) if receipt is not None else {}
        out["receipt"] = rec_dict
        out["item"] = {
            "number": ref.number,
            "url": created.get("url", ""),
            "id": uid,
            "receipt": rec_dict,
            "assignees": payload.get("assignees", []),
            **{k: payload[k] for k in ("title", "type", "labels")},
        }
        return ref
