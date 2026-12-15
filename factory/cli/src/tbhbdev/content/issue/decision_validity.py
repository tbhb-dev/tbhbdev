"""Amend, replace, withdraw, or expire a Decision and keep the history readable.

Every endpoint is read and checked before the first write. The writes then run
as journaled steps, so a resumed request repeats none of them. While a request
is unfinished, both records carry ``pending_steps``, which keeps the pair out
of authoritative precedent until the last step clears it.
"""

import re
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue import close_status, native_status
from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import link_checks as issue_link_checks
from tbhbdev.content.issue.work_notes import find_comment_by_marker
from tbhbdev.content.issue_client import CheckText, Client, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.model import Refused, render_issue_body, split_issue_record
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

ACTIVE = frozenset({"decided", "active", "amended"})
OPERATORS = frozenset({"tbhb", "@tbhb"})
_LINKS = {
    "supersede": ("supersedes", "superseded_by"),
    "amend": ("amends", "amended_by"),
}
_ENDED = {"supersede": "superseded", "withdraw": "revoked", "expire": "deprecated"}
_CLOSE_STEP = "close_ruling"
_TYPED = re.compile(r"issue:(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>\d+)")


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
    sides = ("successor", "ruling") if change.successor else ("ruling",)
    closing = (_CLOSE_STEP, close_status.STEP) if change.verb != "amend" else ()
    finishes = tuple(f"finish_{s}" for s in reversed(sides))
    return (*(f"link_{s}" for s in sides), "note", *closing, *finishes)


def _require(ok: object, message: str) -> None:
    if not ok:
        raise Refused(message)


def _active(api: Client, ref: IssueRef, request_id: str) -> Json:
    issue = api.rest("GET", ref.path)
    _, values = split_issue_record(cast("str", issue.get("body") or ""))
    status = (values or {}).get("status")
    resumed = bool(values) and values.get("pending_steps") == [request_id]
    live = issue.get("state") == "open" and status in ACTIVE
    _require(resumed or live, f"{ref.issue_id} is not an active ruling")
    return cast("Json", values)


def _held(values: Json) -> list[str]:
    links = cast("Json", values.get("links") or {})
    return [
        entry
        for key in ("supersedes", "amends")
        for entry in cast("list[str]", links.get(key, []))
    ]


def _reaches(apis: Callable[[str], Client], values: Json, goal: IssueRef) -> bool:
    seen: set[str] = set()
    pending = _held(values)
    while pending:
        entry = pending.pop()
        found = _TYPED.fullmatch(entry)
        if found is None or entry in seen:
            continue
        seen.add(entry)
        ref = IssueRef(found["owner"], found["repo"], int(found["number"]))
        if ref == goal:
            return True
        body = cast(
            "str", apis(f"{ref.owner}/{ref.repo}").rest("GET", ref.path)["body"]
        )
        pending.extend(_held(split_issue_record(body)[1] or {}))
    return False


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


def _ref(change: Change, side: str) -> IssueRef:
    return change.ruling if side == "ruling" else cast("IssueRef", change.successor)


def _payload_body(current: str, change: Change, side: str, *, final: bool) -> str:
    prose, values = split_issue_record(current)
    return render_issue_body(prose, _updated(change, side, values or {}, final=final))


def _note(change: Change) -> str:
    by = f" by {change.successor.issue_id}" if change.successor else ""
    return (
        f"Decision change: {change.verb}{by}. Effective "
        f"{change.effective.isoformat()}. Reason: {change.reason}\n\n"
        f"<!-- tbhbdev-decision:{change.request_id} -->"
    )


def _validate(change: Change, apis: Callable[[str], Client], check: CheckText) -> None:
    ruling_api = apis(f"{change.ruling.owner}/{change.ruling.repo}")
    ruling = _active(ruling_api, change.ruling, change.request_id)
    decided = datetime.fromisoformat(
        cast("str", cast("Json", ruling.get("dates") or {}).get("decided"))
    ).date()
    _require(
        change.effective >= decided,
        f"the effective date precedes the ruling date {decided.isoformat()}",
    )
    sides = [("ruling", ruling_api)]
    if (successor := change.successor) is not None:
        successor_api = apis(f"{successor.owner}/{successor.repo}")
        _require(successor != change.ruling, "a ruling cannot replace itself")
        replacement = _active(successor_api, successor, change.request_id)
        _require(not _reaches(apis, ruling, successor), "the link would form a cycle")
        _require(
            change.verb != "supersede"
            or ruling.get("decided_by") not in OPERATORS
            or replacement.get("decided_by") in OPERATORS,
            "only the operator can replace an operator ruling",
        )
        _require(
            not issue_link_checks.exposes_private_target(
                ruling_api, successor, change.ruling
            ),
            f"a public ruling cannot name a private one: {change.ruling.issue_id}",
        )
        sides.append(("successor", successor_api))
    repo = f"{change.ruling.owner}/{change.ruling.repo}"
    texts = [("issue comment", _note(change))]
    for name, api in sides:
        raw = cast("str", api.rest("GET", _ref(change, name).path).get("body") or "")
        texts.append((f"{name} body", _payload_body(raw, change, name, final=False)))
    for what, text in texts:
        check(ruling_api, text, what, _visibility(ruling_api, repo), repo=repo)


def _write(
    step: str, change: Change, apis: Callable[[str], Client], caller: str
) -> dict[str, int]:
    ruling_api = apis(f"{change.ruling.owner}/{change.ruling.repo}")
    if step == "note":
        body = _note(change)
        found = find_comment_by_marker(ruling_api, change.ruling, body)
        if found is None:
            found = ruling_api.rest(
                "POST", f"{change.ruling.path}/comments", {"body": body}
            )
        _audit(change.ruling, "decision_note", "pass", caller=caller)
        return {"comment_id": cast("int", found["id"])}
    if step == _CLOSE_STEP:
        if ruling_api.rest("GET", change.ruling.path).get("state") != "closed":
            reason = "completed" if change.verb == "supersede" else "not_planned"
            ruling_api.rest(
                "PATCH", change.ruling.path, {"state": "closed", "state_reason": reason}
            )
            _audit(change.ruling, step, caller=caller)
        return {}
    phase, _, side = step.partition("_")
    ref = _ref(change, side)
    api = apis(f"{ref.owner}/{ref.repo}")
    current = cast("str", api.rest("GET", ref.path).get("body") or "")
    body = _payload_body(current, change, side, final=phase == "finish")
    if body != current:
        api.rest("PATCH", ref.path, {"body": body})
        _audit(ref, step, caller=caller)
    return {}


def _normalize_pending(
    receipt: issue_journal.IssueReceipt, steps: tuple[str, ...]
) -> issue_journal.IssueReceipt:
    pending = receipt.pending_steps
    if not pending or close_status.STEP not in steps:
        return receipt
    seen = {*pending, *receipt.completed_steps}
    extra = (_CLOSE_STEP,) * ("finish_ruling" in pending) + (close_status.STEP,)
    if not (missing := tuple(s for s in extra if s not in seen)):
        return receipt
    before = tuple(s for s in pending if not s.startswith("finish_"))
    finishes = tuple(s for s in pending if s.startswith("finish_"))
    return replace(receipt, pending_steps=(*before, *missing, *finishes))


def change_decision(
    change: Change,
    apis: Callable[[str], Client],
    ops: tuple[CheckText, str],
) -> Json:
    """Validate every endpoint, then run the journaled steps once each.

    Raises:
        Refused: A target is inactive, a link would cycle or expose a private
            ruling, the dates disagree, or the replacement lacks authority.
    """
    check, caller = ops
    steps = _steps(change)
    refs = (change.ruling, *([change.successor] if change.successor else []))
    ruling_api = apis(f"{change.ruling.owner}/{change.ruling.repo}")
    plan: list[native_status.StatusWrite] = []

    def _plan_done() -> None:
        plan[:] = [
            native_status.plan_status(ruling_api, change.ruling, close_status.DONE)
        ]

    def validate(pending: Sequence[str]) -> None:
        if len(pending) == len(steps):
            _validate(change, apis, check)
        if close_status.STEP in pending:
            _plan_done()

    journal = issue_journal.IssueJournal()
    with (
        journal.request(change.request_id),
        issue_journal.write_request(
            refs, change.verb, {"change": repr(change)}, steps, validate
        ) as state,
    ):
        _, receipt = cast(
            "tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt]", state
        )
        receipt = _normalize_pending(receipt, steps)
        if close_status.STEP in receipt.pending_steps and not plan:
            _plan_done()
        for step in receipt.pending_steps:
            if step == close_status.STEP:
                close_status.set_done(ruling_api, change.ruling, plan[0], caller)
                data: dict[str, int] = {}
            else:
                data = _write(step, change, apis, caller)
            receipt = journal.advance(receipt, step, change.ruling.issue_id, data=data)
    return {"steps": list(steps), "request_id": change.request_id}
