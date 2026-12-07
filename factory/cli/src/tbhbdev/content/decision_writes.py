"""Propose, answer, and record Decision issues with precedent routing."""

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, cast
from uuid import uuid4

from tbhbdev import adr_decision
from tbhbdev.content.issue_client import REQUESTS_APP, Client, GitHubClient, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.issue_transitions import TransitionContext
from tbhbdev.content_decision_record import DecisionRecord
from tbhbdev.content_model import Json, Refused, split_issue_record

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

_PULL_URL = r"https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9._-]+/pull/[1-9][0-9]*"
_LINK_LINE = re.compile(
    rf"^{adr_decision.ADR_LINK_KEY}:[ \t]*({_PULL_URL})[ \t]*$", re.MULTILINE
)
_RECORD_BLOCK = re.compile(r"```json[ \t]+tbhbdev-record\r?\n.*?```", re.DOTALL)
_PR_URL_RE = re.compile(
    r"^(?:https://github\.com/)?([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)"
    r"(?:/pull/|#)([1-9][0-9]*)$"
)


@dataclass(frozen=True)
class ProposalSpec:
    """Optional details and precedent links for a proposed Decision issue."""

    private_repo: str | None = None
    options: Sequence[str] = ()
    recommendation: str | None = None
    undo: str = ""
    decider: str = "Operator"
    reversible: bool = True
    cites: Sequence[str] = ()
    amends: Sequence[str] = ()
    supersedes: Sequence[str] = ()
    resolves: Sequence[str] = ()
    scope: Sequence[str] = ()
    labels: Sequence[str] = ()
    question_id: str | None = None
    snapshot_rows: Sequence[Json] = ()
    repo_visibilities: Mapping[str, str] | None = None


type WriteOps = tuple[
    Callable[..., Client], Callable[..., None], Callable[..., IssueRef | Json]
]


def _find_precedent_key(
    states: dict[str, tuple[Json, bool, str]], ref_id: str
) -> str | None:
    if ref_id in states:
        return ref_id
    target = ref_id.casefold()
    return next(
        (
            key
            for key, (issue, _, _) in states.items()
            if target in (key.casefold(), str(issue.get("address", "")).casefold())
        ),
        None,
    )


def _precedent_needs_private(
    references: Sequence[str],
    states: dict[str, tuple[Json, bool, str]],
    vis_map: dict[str, str],
) -> bool:
    needs_private = False
    for ref_id in references:
        key = _find_precedent_key(states, ref_id)
        if key is None:
            message = f"unreadable precedent: {ref_id}"
            raise Refused(message)
        issue, has_record, status = states[key]
        if not has_record or status == "unknown":
            message = f"unreadable precedent: {ref_id}"
            raise Refused(message)
        prec_repo = str(issue.get("repo", ""))
        prec_vis = vis_map.get(
            prec_repo.casefold(),
            str(issue.get("visibility", "")).upper(),
        )
        if prec_vis != "PUBLIC":
            needs_private = True
    return needs_private


def resolve_destination(
    repo: str,
    private_repo: str | None,
    references: Sequence[str],
    snapshot_rows: Sequence[Json] = (),
    repo_visibilities: Mapping[str, str] | None = None,
) -> str:
    """Resolve cited/amended/superseded precedent and select the destination repo."""
    if not references:
        return repo
    states = adr_decision.precedent_states(list(snapshot_rows))
    vis_map = {k.casefold(): v.upper() for k, v in (repo_visibilities or {}).items()}
    if not _precedent_needs_private(references, states, vis_map):
        return repo
    if vis_map.get(repo.casefold()) == "PRIVATE":
        return repo
    if private_repo and vis_map.get(private_repo.casefold()) == "PRIVATE":
        return private_repo
    message = "missing private route: private precedent requires a private companion"
    raise Refused(message)


def _replace_record_block(body: str, values: Json) -> str:
    encoded = json.dumps({"version": 1, "values": values}, indent=2)
    block = f"```json tbhbdev-record\n{encoded}\n```"
    if _RECORD_BLOCK.search(body):
        return _RECORD_BLOCK.sub(lambda _: block, body, count=1)
    return f"{body.rstrip()}\n\n{block}\n"


def _proposal_body(
    question_id: str,
    question: str,
    spec: ProposalSpec,
    *,
    today: date | None = None,
) -> str:
    sections = [f"## {adr_decision.QUESTION}\n\n{question.strip()}"]
    if spec.options:
        rendered = "\n".join(f"{i}. {opt}" for i, opt in enumerate(spec.options, 1))
        sections.append(f"## {adr_decision.OPTIONS}\n\n{rendered}")
    if spec.recommendation:
        sections.append(
            f"## {adr_decision.RECOMMENDATION}\n\n{spec.recommendation.strip()}"
        )
    if spec.undo.strip():
        sections.append(f"## {adr_decision.UNDO}\n\n{spec.undo.strip()}")
    links = {
        k: list(v)
        for k, v in (
            ("amends", spec.amends),
            ("supersedes", spec.supersedes),
            ("resolves", spec.resolves),
        )
        if v
    }
    values: Json = {
        "id": question_id,
        "question_id": question_id,
        "type": adr_decision.DECISION_TYPE,
        "status": "proposed",
        "decider": spec.decider,
        "decided_by": "pending",
        "reversible": spec.reversible,
        "dates": {"decided": (today or datetime.now(UTC).date()).isoformat()},
        "basis": list(spec.cites),
        "undo": spec.undo.strip(),
        "links": links,
    }
    if spec.scope:
        values["scope"] = list(spec.scope)
    return _replace_record_block("\n\n".join(sections), values)


def propose_decision(
    target: tuple[str, str, str],
    *,
    ops: WriteOps,
    spec: ProposalSpec | None = None,
    ctx: TransitionContext | None = None,
) -> Json:
    """Route and create a proposed Decision issue using the requests App."""
    repo, title, question = target
    opts, tx = spec or ProposalSpec(), ctx or TransitionContext()
    reserved_id = opts.question_id or f"decision:{uuid4()}"
    api = ops[0](tx.client, repo, app=REQUESTS_APP)
    prec_repos = [
        str(row.get("repo", "")) for row in opts.snapshot_rows if row.get("repo")
    ]
    vis = dict(opts.repo_visibilities or {})
    repos = [repo, *([opts.private_repo] if opts.private_repo else []), *prec_repos]
    for name in repos:
        if name and not any(k.casefold() == name.casefold() for k in vis):
            vis[name] = _visibility(api, name)
    destination = resolve_destination(
        repo,
        opts.private_repo,
        [*opts.cites, *opts.amends, *opts.supersedes],
        snapshot_rows=opts.snapshot_rows,
        repo_visibilities=vis,
    )
    if isinstance(api, GitHubClient):
        api.configure(destination, app=REQUESTS_APP)
    body = _proposal_body(reserved_id, question, opts)
    created = ops[2](
        destination,
        title,
        body,
        issue_type="Decision",
        labels=opts.labels,
        client=api,
        caller=tx.caller,
        dry_run=tx.dry_run,
    )
    issue_id = created.issue_id if isinstance(created, IssueRef) else None
    return {
        "question_id": reserved_id,
        "id": reserved_id,
        "destination": destination,
        "issue": issue_id,
        "app": REQUESTS_APP,
        "dry_run": tx.dry_run,
    }


def _apply_answer(
    issue: Json, choice: str, *, actor: str, undo: str | None
) -> tuple[str, str, Json]:
    if not choice.strip():
        message = "Decision answer requires a non-empty choice"
        raise Refused(message)
    if issue.get("state") == "closed":
        message = "Decision issue is closed"
        raise Refused(message)
    body = str(issue.get("body") or "")
    _, values = split_issue_record(body)
    kind = issue.get("type")
    is_decision = (
        isinstance(kind, dict) and kind.get("name") == adr_decision.DECISION_TYPE
    ) or (isinstance(values, dict) and values.get("type") == adr_decision.DECISION_TYPE)
    if not isinstance(values, dict) or not is_decision:
        message = "issue is not a valid Decision proposal"
        raise Refused(message)
    if values.get("answer_id") or values.get("status") != "proposed":
        message = "Decision issue has already been answered"
        raise Refused(message)
    login = actor.strip().lstrip("@")
    if not login:
        message = "cannot determine authenticated actor for decision answer"
        raise Refused(message)
    question_id = str(
        values.get("question_id") or values.get("id") or f"issue:{issue['address']}"
    )
    answer_id = f"answer:{uuid4()}"
    decided_by = f"@{login}"
    evidence = f"issue:{issue['address']}"
    basis_kind = "operator-direct" if login == "tbhb" else "authenticated-actor"
    authority_basis: Json = {"kind": basis_kind, "evidence": evidence}
    basis = list(cast("list[str]", values.get("basis", [])))
    if evidence not in basis:
        basis.append(evidence)
    updated_values: Json = {
        **values,
        "id": question_id,
        "question_id": question_id,
        "answer_id": answer_id,
        "status": "decided",
        "decided_by": decided_by,
        "authority_basis": authority_basis,
        "basis": basis,
        "choice": choice.strip(),
        "dates": {"decided": datetime.now(UTC).date().isoformat()},
    }
    if undo is not None:
        updated_values["undo"] = undo.strip()
    updated_body = _replace_record_block(body, updated_values)
    comment = f"Answer ({answer_id}) by {decided_by} [{basis_kind}]: {choice.strip()}"
    receipt: Json = {
        "question_id": question_id,
        "answer_id": answer_id,
        "issue": issue["address"],
        "decided_by": decided_by,
        "authority_basis": authority_basis,
        "status": "decided",
    }
    return updated_body, comment, receipt


def answer_decision(
    ref: IssueRef,
    choice: str,
    *,
    ops: WriteOps,
    undo: str | None = None,
    ctx: TransitionContext | None = None,
) -> Json:
    """Answer a Decision once, deriving authority from the authenticated actor."""
    tx = ctx or TransitionContext()
    repo = f"{ref.owner}/{ref.repo}"
    api = ops[0](tx.client, repo, app=REQUESTS_APP)
    issue = api.rest("GET", ref.path) | {"address": ref.issue_id}
    actor = str(api.rest("GET", "/user").get("login") or "")
    updated_body, comment, receipt = _apply_answer(
        issue, choice, actor=actor, undo=undo
    )
    repo_vis = _visibility(api, repo)
    ops[1](api, updated_body, "decision body", repo_vis, repo=repo)
    ops[1](api, comment, "decision answer comment", repo_vis, repo=repo)
    if not tx.dry_run:
        api.rest("PATCH", ref.path, {"body": updated_body})
        api.rest("POST", f"{ref.path}/comments", {"body": comment})
        _audit(ref, "decision_answer", "pass", caller=tx.caller, app=REQUESTS_APP)
    return receipt | {"app": REQUESTS_APP, "dry_run": tx.dry_run}


def _parse_pr_ref(raw: str) -> tuple[str, str, int, str]:
    match = _PR_URL_RE.match(raw.strip())
    if match is None:
        message = f"invalid pull request reference: {raw!r}"
        raise Refused(message)
    owner, repo, num = match.groups()
    return owner, repo, int(num), f"https://github.com/{owner}/{repo}/pull/{num}"


def _validated_record(
    body: str, address: object, undo: str | None
) -> tuple[Json, str, str]:
    _, values = split_issue_record(body)
    if not isinstance(values, dict) or values.get("status") not in {
        "decided",
        "waiting",
    }:
        message = "Decision issue must be answered before recording"
        raise Refused(message)
    question_id = values.get("question_id") or values.get("id")
    answer_id = values.get("answer_id")
    if (
        not isinstance(question_id, str)
        or not isinstance(answer_id, str)
        or not question_id
        or not answer_id
        or question_id == answer_id
    ):
        message = "Decision record requires distinct question and answer IDs"
        raise Refused(message)
    undo_text = (undo if undo is not None else str(values.get("undo") or "")).strip()
    if not undo_text:
        message = "Decision record requires undo"
        raise Refused(message)
    updated_values: Json = {**values, "undo": undo_text}
    record = DecisionRecord.from_dict(updated_values)
    known = {f"issue:{address}"} | set(record.basis)
    if (
        adr_decision.check_authority(
            record, updated_values.get("authority_basis"), known
        )
        != "operator"
    ):
        message = "Decision record requires operator authority"
        raise Refused(message)
    return updated_values, question_id, answer_id


def _prepare_record(
    issue: Json,
    *,
    pr_url: str | None,
    pr_merged: bool,
    undo: str | None,
) -> tuple[str, bool, Json]:
    body = str(issue.get("body") or "")
    updated_values, question_id, answer_id = _validated_record(
        body, issue["address"], undo
    )
    labels = issue.get("labels")
    is_adr = isinstance(labels, list) and any(
        lbl == adr_decision.ADR_LABEL
        or (isinstance(lbl, dict) and lbl.get("name") == adr_decision.ADR_LABEL)
        for lbl in cast("list[object]", labels)
    )
    match = _LINK_LINE.search(body)
    effective_pr = pr_url or (match.group(1) if match else None)
    if is_adr and not effective_pr:
        message = "architecture ruling requires a record PR before closure"
        raise Refused(message)
    should_close = not is_adr or pr_merged
    updated_values["status"] = "active" if should_close else "decided"
    updated_body = body
    if effective_pr and not _LINK_LINE.search(updated_body):
        prose, _ = split_issue_record(updated_body)
        updated_body = (
            f"{prose.rstrip()}\n\n{adr_decision.ADR_LINK_KEY}: {effective_pr}\n"
        )
    updated_body = _replace_record_block(updated_body, updated_values)
    receipt: Json = {
        "question_id": question_id,
        "answer_id": answer_id,
        "issue": issue["address"],
        "status": "recorded" if should_close else "waiting",
        "closed": should_close,
        "record_pr": effective_pr,
        "authority_basis": updated_values.get("authority_basis"),
    }
    return updated_body, should_close, receipt


def record_decision(
    ref: IssueRef,
    *,
    ops: WriteOps,
    record_pr: str | None = None,
    undo: str | None = None,
    ctx: TransitionContext | None = None,
) -> Json:
    """Record a Decision after checking authority, undo, and architecture PR merge."""
    tx = ctx or TransitionContext()
    repo = f"{ref.owner}/{ref.repo}"
    api = ops[0](tx.client, repo, app=REQUESTS_APP)
    issue = api.rest("GET", ref.path) | {"address": ref.issue_id}
    pr_url: str | None = None
    pr_merged = False
    if record_pr is not None:
        pr_owner, pr_repo, pr_num, pr_url = _parse_pr_ref(record_pr)
        pr = api.rest("GET", f"/repos/{pr_owner}/{pr_repo}/pulls/{pr_num}")
        pr_merged = bool(pr.get("merged") or pr.get("merged_at"))
    updated_body, should_close, receipt = _prepare_record(
        issue, pr_url=pr_url, pr_merged=pr_merged, undo=undo
    )
    ops[1](api, updated_body, "decision body", _visibility(api, repo), repo=repo)
    if not tx.dry_run:
        patch: Json = {"body": updated_body}
        if should_close:
            patch["state"] = "closed"
            patch["state_reason"] = "completed"
        api.rest("PATCH", ref.path, patch)
        _audit(ref, "decision_record", "pass", caller=tx.caller, app=REQUESTS_APP)
    return receipt | {"app": REQUESTS_APP, "dry_run": tx.dry_run}
