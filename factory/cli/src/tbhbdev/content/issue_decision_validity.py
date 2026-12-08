"""Amend, replace, withdraw, or expire a Decision and keep the history readable.

Every endpoint is read and checked before the first write. The writes then run
as journaled steps, so a resumed request repeats none of them. While a request
is unfinished, both records carry ``pending_steps``, which keeps the pair out
of authoritative precedent until the last step clears it.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, cast

from tbhbdev.content import issue_journal, issue_link_checks
from tbhbdev.content.issue_client import CheckText, Client, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.issue_work_notes import find_comment_by_marker
from tbhbdev.content_model import Json, Refused, render_issue_body, split_issue_record

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

ACTIVE = frozenset({"decided", "active", "amended"})
OPERATORS = frozenset({"tbhb", "@tbhb"})
_LINKS = {
    "supersede": ("supersedes", "superseded_by"),
    "amend": ("amends", "amended_by"),
}
_ENDED = {"supersede": "superseded", "withdraw": "revoked", "expire": "deprecated"}
_TYPED = re.compile(r"issue:(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>\d+)")
_SIDES = {
    "link_ruling": ("ruling", False),
    "link_successor": ("successor", False),
    "finish_ruling": ("ruling", True),
    "finish_successor": ("successor", True),
}
_VERBS = {
    "supersede": "Superseded by {}",
    "amend": "Amended by {}",
    "withdraw": "Withdrawn",
    "expire": "Expired",
}


@dataclass(frozen=True)
class Change:
    """A ruling, the decision that replaces or amends it, and why."""

    verb: str
    ruling: IssueRef
    successor: IssueRef | None
    effective: date
    reason: str
    request_id: str


def _steps(change: Change) -> tuple[str, ...]:
    if change.successor is None:
        return ("link_ruling", "note", "finish_ruling")
    return (
        "link_successor",
        "link_ruling",
        "note",
        "finish_successor",
        "finish_ruling",
    )


def _active(api: Client, ref: IssueRef) -> tuple[Json, Json]:
    issue = api.rest("GET", ref.path)
    _, values = split_issue_record(cast("str", issue.get("body") or ""))
    if issue.get("state") != "open" or not values or values.get("status") not in ACTIVE:
        message = f"{ref.issue_id} is not an active ruling"
        raise Refused(message)
    return issue, values


def _held(values: Json) -> list[str]:
    links = cast("Json", values.get("links") or {})
    return [
        entry
        for key in ("supersedes", "amends")
        for entry in cast("list[str]", links.get(key, []))
    ]


def _reaches(apis: Mapping[str, Client], values: Json, ruling: IssueRef) -> bool:
    seen: set[str] = set()
    pending = _held(values)
    while pending:
        entry = pending.pop()
        found = _TYPED.fullmatch(entry)
        if found is None or entry in seen:
            continue
        seen.add(entry)
        ref = IssueRef(found["owner"], found["repo"], int(found["number"]))
        if ref == ruling:
            return True
        api = apis.get(f"{ref.owner}/{ref.repo}")
        if api is not None:
            pending.extend(_held(_active_or_empty(api, ref)))
    return False


def _active_or_empty(api: Client, ref: IssueRef) -> Json:
    body = cast("str", api.rest("GET", ref.path).get("body") or "")
    return split_issue_record(body)[1] or {}


def _updated(change: Change, side: str, values: Json, *, final: bool) -> Json:
    record = dict(values)
    if change.successor is not None:
        forward, inverse = _LINKS[change.verb]
        key, other = (
            (forward, change.ruling)
            if side == "successor"
            else (inverse, change.successor)
        )
        links = dict(cast("Json", record.get("links") or {}))
        held = cast("list[str]", links.get(key, []))
        entry = f"issue:{other.issue_id}"
        links[key] = held if entry in held else [*held, entry]
        record["links"] = links
    if side == "ruling" and change.verb != "amend":
        effective = change.effective.isoformat()
        dates = cast("Json", record.get("dates") or {})
        record["dates"] = {**dates, "closed": effective}
        record["status"] = _ENDED[change.verb]
        record["ended"] = {
            "kind": change.verb,
            "reason": change.reason,
            "effective": effective,
        }
    if final:
        record.pop("pending_steps", None)
    else:
        record["pending_steps"] = [change.request_id]
    return record


def _payload(
    api: Client, change: Change, side: str, *, final: bool
) -> tuple[IssueRef, Json]:
    ref = change.ruling if side == "ruling" else cast("IssueRef", change.successor)
    prose, values = split_issue_record(cast("str", api.rest("GET", ref.path)["body"]))
    body = render_issue_body(prose, _updated(change, side, values or {}, final=final))
    payload: Json = {"body": body}
    if final and side == "ruling" and change.verb != "amend":
        reason = "completed" if change.verb == "supersede" else "not_planned"
        payload |= {"state": "closed", "state_reason": reason}
    return ref, payload


def _note(change: Change) -> str:
    by = change.successor.issue_id if change.successor else ""
    text = _VERBS[change.verb].format(by)
    return (
        f"{text} on {change.effective.isoformat()}. Reason: {change.reason}\n\n"
        f"<!-- tbhbdev-decision:{change.request_id} -->"
    )


def _validate(change: Change, apis: Mapping[str, Client], check: CheckText) -> None:
    ruling_api = apis[f"{change.ruling.owner}/{change.ruling.repo}"]
    _, ruling = _active(ruling_api, change.ruling)
    decided = datetime.fromisoformat(
        cast("str", cast("Json", ruling.get("dates") or {}).get("decided"))
    ).date()
    if change.effective < decided:
        message = f"the effective date precedes the ruling date {decided.isoformat()}"
        raise Refused(message)
    texts = {"issue comment": _note(change)}
    sides = [("ruling", ruling_api)]
    if (successor := change.successor) is not None:
        successor_api = apis[f"{successor.owner}/{successor.repo}"]
        if successor == change.ruling:
            message = f"{successor.issue_id} cannot replace or amend itself"
            raise Refused(message)
        _, replacement = _active(successor_api, successor)
        if _reaches(apis, replacement, change.ruling):
            message = "the link would form a cycle"
            raise Refused(message)
        if (
            change.verb == "supersede"
            and ruling.get("decided_by") in OPERATORS
            and replacement.get("decided_by") not in OPERATORS
        ):
            message = "only the operator can replace an operator ruling"
            raise Refused(message)
        if issue_link_checks.exposes_private_target(
            ruling_api, successor, change.ruling
        ):
            message = (
                f"a public ruling cannot name a private one: {change.ruling.issue_id}"
            )
            raise Refused(message)
        sides.append(("successor", successor_api))
    for name, api in sides:
        texts[f"{name} body"] = cast(
            "str", _payload(api, change, name, final=False)[1]["body"]
        )
    for what, text in texts.items():
        repo = f"{change.ruling.owner}/{change.ruling.repo}"
        check(ruling_api, text, what, _visibility(ruling_api, repo), repo=repo)


def _write(
    step: str, change: Change, apis: Mapping[str, Client], caller: str
) -> dict[str, int]:
    ruling_api = apis[f"{change.ruling.owner}/{change.ruling.repo}"]
    if step == "note":
        body = _note(change)
        found = find_comment_by_marker(ruling_api, change.ruling, body)
        if found is None:
            found = ruling_api.rest(
                "POST", f"{change.ruling.path}/comments", {"body": body}
            )
        _audit(change.ruling, "decision_note", "pass", caller=caller)
        return {"comment_id": cast("int", found["id"])}
    side, final = _SIDES[step]
    ref = change.ruling if side == "ruling" else cast("IssueRef", change.successor)
    api = apis[f"{ref.owner}/{ref.repo}"]
    ref, payload = _payload(api, change, side, final=final)
    api.rest("PATCH", ref.path, payload)
    _audit(ref, step, caller=caller)
    return {}


def change_decision(
    change: Change,
    apis: Mapping[str, Client],
    ops: tuple[CheckText, str],
    *,
    dry_run: bool = False,
) -> Json:
    """Validate every endpoint, then run the journaled steps once each.

    Raises:
        Refused: A target is inactive, a link would cycle or expose a private
            ruling, the dates disagree, or the replacement lacks authority.
    """
    check, caller = ops
    steps = _steps(change)
    refs = (change.ruling, *([change.successor] if change.successor else []))

    def validate(pending: Sequence[str]) -> None:
        if len(pending) == len(steps):
            _validate(change, apis, check)

    if dry_run:
        validate(steps)
        return {"dry_run": True, "steps": list(steps), "note": _note(change)}
    journal = issue_journal.IssueJournal()
    inputs = {
        "to": [r.issue_id for r in refs],
        "on": change.effective.isoformat(),
        "reason": change.reason,
    }
    with (
        journal.request(change.request_id),
        issue_journal.write_request(
            refs, change.verb, inputs, steps, validate
        ) as state,
    ):
        _, receipt = cast(
            "tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt]", state
        )
        for step in receipt.pending_steps:
            data = _write(step, change, apis, caller)
            receipt = journal.advance(receipt, step, change.ruling.issue_id, data=data)
    return {"dry_run": False, "steps": list(steps), "request_id": change.request_id}
