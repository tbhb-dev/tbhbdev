"""Validate, journal, and coordinate Decision issue ruling mutations."""

import subprocess  # nosec B404
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, cast
from uuid import uuid4

from tbhbdev.content import issue_decision_steps as steps_mod
from tbhbdev.content import issue_journal
from tbhbdev.content.issue_client import CheckText, Client, IssueRef
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content_model import Json, Refused

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from tbhbdev.content_decision_record import DecisionRecord

type ResolveClient = Callable[..., Client]

_ACTIVE_STATUSES = frozenset({"active", "decided"})
_SUCCESSOR_STATUSES = frozenset({"proposed", "decided", "active"})
_DECISION_STEPS: dict[bool, tuple[str, ...]] = {
    True: ("write_target", "write_successor", "add_note", "verify_pair"),
    False: ("write_target", "add_note"),
}
_OPERATIONS: dict[str, tuple[bool, str | None, str | None, str | None]] = {
    "supersede": (True, "supersedes", "superseded_by", "superseded"),
    "amend": (True, "amends", "amended_by", None),
    "withdraw": (False, None, None, "revoked"),
    "expire": (False, None, None, "deprecated"),
}


@dataclass(frozen=True)
class DecisionOptions:
    """Options for ruling lifecycle mutations."""

    actor: str = "@tbhb"
    client: Client | None = None
    caller: str = "tbhbdev"
    dry_run: bool = False
    request_id: str | None = None


def _is_operator_ruling(record: DecisionRecord, values: Mapping[str, object]) -> bool:
    basis = values.get("authority_basis")
    if not isinstance(basis, dict):
        return False
    evidence, kind = basis.get("evidence"), basis.get("kind")
    if not isinstance(evidence, str) or evidence not in record.basis:
        return False
    return kind == "pre-authorization" or (
        kind == "operator-direct" and record.decided_by in {"tbhb", "@tbhb"}
    )


def _check_cycle(
    api: Client,
    target_ref: IssueRef,
    target_rec: DecisionRecord,
    successor_rec: DecisionRecord,
) -> None:
    if successor_rec.id in (
        *target_rec.links.supersedes,
        *target_rec.links.amends,
    ) or target_rec.id in (
        *successor_rec.links.superseded_by,
        *successor_rec.links.amended_by,
    ):
        msg = "the link would form a cycle"
        raise Refused(msg)
    seen = {target_rec.id}
    pending = [*target_rec.links.supersedes, *target_rec.links.amends]
    while pending:
        node_id = pending.pop()
        if node_id == successor_rec.id:
            msg = "the link would form a cycle"
            raise Refused(msg)
        if node_id in seen:
            continue
        seen.add(node_id)
        _, _, raw_num = node_id.partition(":")
        if raw_num.isdigit():
            with suppress(
                Refused, OSError, KeyError, ValueError, subprocess.SubprocessError
            ):
                _, _, _, rec = steps_mod.parse_decision(
                    api, IssueRef(target_ref.owner, target_ref.repo, int(raw_num))
                )
                pending.extend((*rec.links.supersedes, *rec.links.amends))


def _effective_date(raw: str | None, decided: str) -> str:
    effective = raw or datetime.now(UTC).date().isoformat()
    try:
        eff_date = date.fromisoformat(effective)
    except ValueError as exc:
        msg = f"invalid effective date: {effective!r}"
        raise Refused(msg) from exc
    if eff_date < date.fromisoformat(decided):
        msg = f"effective date {effective} precedes ruling date {decided}"
        raise Refused(msg)
    return effective


def _validate_pair(
    action: str,
    target: tuple[IssueRef, Client, Json, Json, DecisionRecord, str],
    successor: tuple[IssueRef, Client, Json, str, Json, DecisionRecord],
    pair_ctx: tuple[tuple[str, str] | None, Sequence[str], CheckText],
) -> None:
    t_ref, t_api, t_issue, t_vals, t_rec, t_vis = target
    s_ref, s_api, s_issue, s_prose, s_vals, s_rec = successor
    s_link, pending, check_text = pair_ctx
    if t_ref == s_ref or t_issue.get("id") == s_issue.get("id") or t_rec.id == s_rec.id:
        msg = f"{s_ref.issue_id} cannot {action} itself"
        raise Refused(msg)
    if "write_successor" in pending and (
        s_rec.status not in _SUCCESSOR_STATUSES or s_vals.get("pending_steps")
    ):
        msg = f"successor {s_ref.issue_id} is inactive or has pending steps"
        raise Refused(msg)
    if "write_target" in pending:
        _check_cycle(t_api, t_ref, t_rec, s_rec)
    if date.fromisoformat(s_rec.dates.decided) < date.fromisoformat(
        t_rec.dates.decided
    ):
        msg = (
            f"successor date {s_rec.dates.decided} precedes "
            f"ruling date {t_rec.dates.decided}"
        )
        raise Refused(msg)
    if _is_operator_ruling(t_rec, t_vals) and not _is_operator_ruling(s_rec, s_vals):
        msg = f"unauthorized {action} of operator ruling {t_ref.issue_id}"
        raise Refused(msg)
    s_repo = f"{s_ref.owner}/{s_ref.repo}"
    s_vis = (
        t_vis if s_repo == f"{t_ref.owner}/{t_ref.repo}" else _visibility(s_api, s_repo)
    )
    if t_vis == "PRIVATE" and s_vis != "PRIVATE":
        msg = f"a public successor cannot link to private ruling {t_ref.issue_id}"
        raise Refused(msg)
    check_text(
        s_api,
        steps_mod.record_body(s_prose, s_vals, s_link, None),
        "issue body",
        s_vis,
        repo=s_repo,
    )


def _validate_update(
    action: str,
    target_ctx: tuple[
        IssueRef, Client, Json, str, Json, DecisionRecord, tuple[str, str] | None, Json
    ],
    successor: tuple[IssueRef, Client, tuple[Json, str, Json, DecisionRecord]] | None,
    meta: tuple[tuple[str, str] | None, str, str, str, Sequence[str]],
    check_text: CheckText,
) -> None:
    target, target_api, t_issue, t_prose, t_vals, t_rec, t_link, t_extra = target_ctx
    s_link, effective, reason, actor, pending = meta
    if "write_target" in pending and (
        t_rec.status not in _ACTIVE_STATUSES or t_vals.get("pending_steps")
    ):
        msg = f"cannot {action} inactive or pending decision {target.issue_id}"
        raise Refused(msg)
    t_repo = f"{target.owner}/{target.repo}"
    t_vis = _visibility(target_api, t_repo)
    if successor is not None:
        s_ref, s_api, s_data = successor
        _validate_pair(
            action,
            (target, target_api, t_issue, t_vals, t_rec, t_vis),
            (s_ref, s_api, *s_data),
            (s_link, pending, check_text),
        )
    elif _is_operator_ruling(t_rec, t_vals) and actor not in {"tbhb", "@tbhb"}:
        msg = f"unauthorized {action} of operator ruling {target.issue_id}"
        raise Refused(msg)
    check_text(
        target_api,
        steps_mod.record_body(t_prose, t_vals, t_link, None, t_extra),
        "issue body",
        t_vis,
        repo=t_repo,
    )
    s_note = (successor[0], successor[2][3]) if successor else None
    note = steps_mod.note_text(action, effective, reason, s_note, "dry-run")
    check_text(target_api, note, "issue comment", t_vis, repo=t_repo)


def _target_extra(
    action: str,
    target_status: str | None,
    t_vals: Json,
    meta: tuple[str, str, bool],
) -> Json:
    effective, reason, paired = meta
    if not paired and not reason.strip():
        msg = f"{action} requires a non-empty reason"
        raise Refused(msg)
    extra: Json = {}
    if target_status is not None:
        dates = dict(cast("Mapping[str, object]", t_vals.get("dates") or {}))
        extra.update(status=target_status, dates={**dates, "closed": effective})
    if not paired:
        extra.update(reason=reason.strip(), effective_date=effective)
    return extra


def _request_ctx(request_id: str | None) -> nullcontext[None]:
    if issue_journal.current_request.get() is not None:
        return nullcontext()
    return cast(
        "nullcontext[None]",
        issue_journal.IssueJournal().request(request_id or uuid4().hex),
    )


def update_decision(
    action: str,
    target: IssueRef,
    successor: IssueRef | None,
    ops: tuple[ResolveClient, CheckText],
    meta: tuple[str, str | None, DecisionOptions | None],
) -> Json:
    """Validate, journal, and execute a Decision lifecycle mutation."""
    resolve_client, check_text = ops
    reason, effective_date, opts = meta
    opts = opts or DecisionOptions()
    paired, forward, inverse, target_status = _OPERATIONS[action]
    target_api = resolve_client(
        opts.client, f"{target.owner}/{target.repo}", app="requests"
    )
    s_api = (
        resolve_client(
            opts.client, f"{successor.owner}/{successor.repo}", app="requests"
        )
        if successor
        else None
    )
    t_issue, t_prose, t_vals, t_rec = steps_mod.parse_decision(target_api, target)
    s_data = (
        steps_mod.parse_decision(cast("Client", s_api), successor)
        if successor
        else None
    )
    effective = _effective_date(effective_date, t_rec.dates.decided)
    t_extra = _target_extra(action, target_status, t_vals, (effective, reason, paired))
    t_link = (inverse, s_data[3].id) if inverse and s_data else None
    s_link = (forward, t_rec.id) if forward else None
    s_info = (
        (successor, cast("Client", s_api), s_data) if successor and s_data else None
    )
    steps = _DECISION_STEPS[paired]
    out: Json = {
        "dry_run": opts.dry_run,
        "operation": action,
        "target": target.issue_id,
        "effective_date": effective,
        **({"successor": successor.issue_id} if successor else {}),
    }
    t_ctx = (target, target_api, t_issue, t_prose, t_vals, t_rec, t_link, t_extra)
    if opts.dry_run:
        _validate_update(
            action,
            t_ctx,
            s_info,
            (s_link, effective, reason, opts.actor, steps),
            check_text,
        )
        return out
    refs = (target, successor) if successor else (target,)
    inputs: Json = {
        "op": action,
        "target": target.issue_id,
        "successor": successor.issue_id if successor else None,
        "effective_date": effective,
        "reason": reason,
    }
    s_ctx = (
        (successor, cast("Client", s_api), s_data[1], s_data[2], s_link, s_data[3])
        if successor and s_data
        else None
    )
    with (
        _request_ctx(opts.request_id),
        issue_journal.write_request(
            refs,
            f"decision_{action}",
            inputs,
            steps,
            lambda p: _validate_update(
                action,
                t_ctx,
                s_info,
                (s_link, effective, reason, opts.actor, p),
                check_text,
            ),
        ) as state,
    ):
        steps_mod.apply_steps(
            (target, target_api, t_prose, t_vals, t_link, t_extra),
            s_ctx,
            (t_rec.id, effective, forward, inverse),
            (action, reason, opts.caller, steps),
            state,
        )
    return out
