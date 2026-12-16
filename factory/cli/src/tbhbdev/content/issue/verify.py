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
_CALLER = "tbhbdev issue verify"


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


def _set_verification(api: Client, ref: IssueRef) -> None:
    org_fields.set_org_fields(
        ref, {"Verification": "Verified"}, client=api, caller=_CALLER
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
    step_state: tuple[
        tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt],
        bool,
    ],
) -> tuple[int, issue_journal.IssueReceipt]:
    (journal, receipt), existing = step_state
    if "add_comment" in receipt.pending_steps:
        cid = work_notes.post_marked_comment(
            api, ref, _note(evidence, receipt.opaque_marker), _CALLER, existing=existing
        )
        receipt = journal.advance(
            receipt, "add_comment", ref.issue_id, data={"comment_id": cid}
        )
    if "set_verification" in receipt.pending_steps:
        _set_verification(api, ref)
        receipt = journal.advance(receipt, "set_verification", ref.issue_id)
    return cast("int", receipt.data["comment_id"]), receipt


def verify_issue(
    ref: IssueRef,
    evidence: str,
    *,
    client: Client | None = None,
    dry_run: bool = False,
    request_id: str | None = None,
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
    ledger = issue_journal.IssueJournal()
    req_id = request_id or uuid4().hex
    existing = False

    def check(_pending: Sequence[str]) -> None:
        nonlocal existing
        existing = ledger.receipt(req_id) is not None
        _validate(api, ref, cleaned)

    inputs: Json = {"evidence": cleaned, "verification": "Verified"}
    with (
        ledger.request(req_id, release_rejected=True),
        issue_journal.write_request(
            (ref,), "add_comment", inputs, _STEPS, check
        ) as state,
    ):
        typed = cast(
            "tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt]", state
        )
        cid, receipt = _apply(api, ref, cleaned, (typed, existing))
    return {
        "dry_run": False,
        "issue": ref.issue_id,
        "verification": "Verified",
        "comment_id": cid,
        "receipt": asdict(receipt),
    }
