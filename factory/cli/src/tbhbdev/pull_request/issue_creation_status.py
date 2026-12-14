"""Write the native status and Work fields of an issue create, once per request."""

from typing import cast

from tbhbdev.content import org_fields
from tbhbdev.content.issue import native_status
from tbhbdev.content.issues import issue_journal
lazy from tbhbdev.content.issue_client import GitHubClient, IssueRef
lazy from tbhbdev.support.json import Json


def set_native_status(
    issue: tuple[IssueRef, str, str],
    context: tuple[GitHubClient, str, issue_journal.IssueJournal | None],
    receipt: Json | None,
) -> None:
    ref, node_id, status = issue
    api, _, journal = context
    # Managed creates with a Work project always carry a journal and a receipt.
    request_id = cast("Json", receipt)["request_id"]
    # Journal the write so a retry keeps a status the operator set after it.
    scope = cast("issue_journal.IssueJournal", journal).request(f"{request_id}:status")
    write = issue_journal.write_request(
        (ref,), "set_status", {"status": status}, ("set_status",), lambda _: None
    )
    with scope, write as state:
        journal_state, entry = cast(
            "tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt]", state
        )
        if not entry.pending_steps:
            return
        status_id = native_status.status_option_id(api, ref.owner, status)
        native_status.set_status(api, node_id, status_id)
        journal_state.advance(entry, "set_status", ref.issue_id)


def legacy_blocker_pending(
    journal: issue_journal.IssueJournal | None, request_id: str | None
) -> bool:
    if journal is None:
        return False
    legacy = journal.receipt(f"{request_id}:blocker")
    return legacy is not None and bool(legacy.pending_steps)


def write_work_fields(
    issue: tuple[IssueRef, dict[str, str], str],
    context: tuple[GitHubClient, str, issue_journal.IssueJournal | None],
    receipt: Json | None,
    node_id: str,
) -> dict[str, str]:
    ref, values, status = issue
    api, caller, journal = context
    done = cast("issue_journal.IssueJournal", journal).receipt(
        f"{cast('Json', receipt)['request_id']}:status"
    )
    # The fields precede the status write, so a completed status receipt means a
    # retry must not restore the initial Readiness over the operator's change,
    # and only the ID is still expected to match.
    rewrite = done is None or bool(done.pending_steps)
    if rewrite:
        org_fields.set_org_fields(ref, values, client=api, caller=caller)
    set_native_status((ref, node_id, status), context, receipt)
    return values if rewrite else {"ID": values["ID"]}
