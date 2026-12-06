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
    try:
        data = tomllib.loads(cfg.read_bytes().decode("utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        _refuse(f"{cfg}: cannot read config: {exc}")
    section = data.get("issues")
    if not isinstance(section, dict) or (pilot := section.get("pilot")) is None:
        return None
    entries = cast("list[object]", pilot) if isinstance(pilot, list) else []
    if not entries or not all(isinstance(e, str) and e for e in entries):
        _refuse(f"{cfg}: [issues] pilot must be a non-empty list of strings")
    return [str(e) for e in entries]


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
    key = hashlib.sha256(request_id.encode("utf-8")).hexdigest()
    path = journal.root / f"uuid-{key}.txt"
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
            else (e.get(key) if isinstance(e, dict) else None),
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
    cb = created.get("body") if isinstance(created, dict) else None
    if not isinstance(created, dict) or not isinstance(cb, str):
        _refuse(f"returned issue {ref.issue_id} is missing body")
    try:
        _, record = split_issue_record(_OPAQUE_MARKER_LINE.sub("", cb))
    except (TypeError, ValueError) as exc:
        _refuse(f"returned issue {ref.issue_id} has invalid record: {exc}")
    rt = created.get("type")
    rf = created.get("fields") or (
        record.get("fields") if isinstance(record, dict) else None
    )
    af = (
        {str(k): str(v) for k, v in cast("dict[object, object]", rf).items()}
        if isinstance(rf, dict)
        else {}
    )
    fields = cast("ProjectFields | None", expected.get("fields")) or {}
    checks: list[tuple[bool, str]] = [
        (
            bool(
                receipt and f"<!-- tbhbdev-issue:{receipt.opaque_marker} -->" not in cb
            ),
            "is missing opaque marker",
        ),
        (
            not isinstance(record, dict) or record.get("id") != expected["uuid"],
            "missing reserved ID",
        ),
        (
            created.get("title") != expected["title"]
            or (rt.get("name") if isinstance(rt, dict) else rt) != expected["type"],
            "title or type mismatch",
        ),
        *(
            (
                bool(
                    [
                        x
                        for x in cast("list[str]", expected[k])
                        if x not in _extract_names(created.get(k), nk)
                    ]
                ),
                f"missing {k}",
            )
            for k, nk in (("labels", "name"), ("assignees", "login"))
        ),
        *(
            (
                isinstance(want := fv.get("text"), str) and af.get(fk) != want,
                f"field {fk!r} mismatch",
            )
            for fk, fv in fields.items()
        ),
    ]
    for bad, msg in checks:
        if bad:
            _refuse(f"returned issue {ref.issue_id} {msg}")
    return created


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
    body = cast("str", payload["body"])
    out = receipt_out if receipt_out is not None else {}
    with ExitStack() as stack:
        if (active := issue_journal.current_request.get()) is None:
            journal, req_id = (
                issue_journal.IssueJournal(),
                request_id or f"create-{uuid.uuid4()}",
            )
            stack.enter_context(journal.request(req_id))
        else:
            journal, req_id = active.journal, active.request_id
        reserved_uuid = _reserve_uuid(journal, req_id)
        record: Json = {"id": reserved_uuid}
        if fields:
            record["fields"] = {
                k: v
                for k, val in fields.items()
                if isinstance(v := val.get("text"), str)
            }
        payload["body"] = render_issue_body(body, record)
        if dry_run:
            ops = [
                "create_issue",
                *(issue_journal.project_steps(fields) if project else []),
                "verify_issue",
            ]
            return {
                "dry_run": True,
                "uuid": reserved_uuid,
                "operations": ops,
                "issue": payload,
            }
        ref = issue_create.create_issue(req, (project, fields))
        receipt = journal.receipt(req_id)
        try:
            created = _verify_created_issue(
                api,
                ref,
                {
                    "uuid": reserved_uuid,
                    "title": payload["title"],
                    "type": payload["type"],
                    "labels": payload["labels"],
                    "assignees": payload.get("assignees", []),
                    "fields": fields,
                },
                receipt,
            )
        except Refused:
            out["receipt"] = (
                asdict(
                    replace(
                        receipt,
                        status="pending",
                        pending_steps=(*receipt.pending_steps, "verify_issue"),
                    )
                )
                if receipt is not None
                else {}
            )
            raise
        rec_dict = asdict(receipt) if receipt is not None else {}
        out["receipt"] = rec_dict
        out["item"] = {
            "number": ref.number,
            "url": created.get("url", ""),
            "id": reserved_uuid,
            "title": payload["title"],
            "type": payload["type"],
            "labels": payload["labels"],
            "assignees": payload.get("assignees", []),
            "receipt": rec_dict,
        }
        return ref
