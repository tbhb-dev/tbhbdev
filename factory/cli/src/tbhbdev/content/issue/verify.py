"""Verify an open Defect issue with cited evidence and set Verification."""

from dataclasses import asdict
from typing import TYPE_CHECKING, cast
from uuid import uuid4

from tbhbdev.content import issues, org_fields
from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import work_notes
from tbhbdev.content.model import Refused
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tbhbdev.content.issue_client import Client, IssueRef

_STEPS = ("add_comment", "set_verification")


def _note(evidence: str, marker: str) -> str:
    return (
        f"Set Verification to `Verified`.\n{evidence}\n\n<!-- tbhbdev-note:{marker} -->"
    )


def _validate(api: Client, ref: IssueRef, evidence: str) -> Json:
    if not evidence:
        msg = "verification evidence must not be blank"
        raise Refused(msg)
    issue = api.rest("GET", ref.path)
    kind = issue.get("type")
    if not isinstance(kind, dict) or kind.get("name") != "Defect":
        msg = "only a Defect can be verified"
        raise Refused(msg)
    if issue.get("state") == "closed":
        msg = f"cannot verify closed issue {ref.issue_id}"
        raise Refused(msg)
    repo = f"{ref.owner}/{ref.repo}"
    issues.check_outgoing(api, _note(evidence, uuid4().hex), "issue comment", repo)
    return org_fields.preview_org_fields(ref, {"Verification": "Verified"}, client=api)


def _set_verification(api: Client, ref: IssueRef, caller: str) -> None:
    org_fields.set_org_fields(
        ref, {"Verification": "Verified"}, client=api, caller=caller
    )
    if org_fields.read_org_fields(ref, client=api).get("Verification") != (
        org_fields.OrgFieldValue("Verified")
    ):
        msg = f"GitHub issue read-back failed for Verification on {ref.issue_id}"
        raise RuntimeError(msg)


def _apply(
    api: Client,
    ref: IssueRef,
    evidence: str,
    caller: str,
    step_state: tuple[
        tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt] | None,
        bool,
    ],
) -> tuple[int, issue_journal.IssueReceipt | None]:
    state, existing = step_state
    if state is None:
        cid = work_notes.post_marked_comment(
            api, ref, _note(evidence, uuid4().hex), caller, existing=False
        )
        _set_verification(api, ref, caller)
        return cid, None
    journal, receipt = state
    if "add_comment" in receipt.pending_steps:
        cid = work_notes.post_marked_comment(
            api, ref, _note(evidence, receipt.opaque_marker), caller, existing=existing
        )
        receipt = journal.advance(
            receipt, "add_comment", ref.issue_id, data={"comment_id": cid}
        )
    if "set_verification" in receipt.pending_steps:
        _set_verification(api, ref, caller)
        receipt = journal.advance(receipt, "set_verification", ref.issue_id)
    return cast("int", receipt.data["comment_id"]), receipt


def verify_issue(
    ref: IssueRef,
    evidence: str,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json:
    """Record verification evidence on a Defect and set Verification to Verified."""
    cleaned = evidence.strip()
    api = issues.resolve_client(client, f"{ref.owner}/{ref.repo}", projects=True)
    if dry_run:
        return {
            "dry_run": True,
            "issue": ref.issue_id,
            "verification": "Verified",
            "steps": list(_STEPS),
            "org_fields": _validate(api, ref, cleaned),
        }
    cur = issue_journal.current_request.get()
    existing = False

    def check(_pending: Sequence[str]) -> None:
        nonlocal existing
        existing = cur is not None and cur.journal.receipt(cur.request_id) is not None
        _validate(api, ref, cleaned)

    inputs: Json = {"evidence": cleaned, "verification": "Verified"}
    with issue_journal.write_request(
        (ref,), "add_comment", inputs, _STEPS, check
    ) as state:
        cid, receipt = _apply(api, ref, cleaned, caller, (state, existing))
    out: Json = {
        "dry_run": False,
        "issue": ref.issue_id,
        "verification": "Verified",
        "comment_id": cid,
    }
    return {**out, "receipt": asdict(receipt)} if receipt is not None else out
