"""Set the native issue status to Done when an issue closes, and read it back."""

from typing import TYPE_CHECKING

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import native_status

if TYPE_CHECKING:
    from tbhbdev.content.issue.native_status import StatusWrite
    from tbhbdev.content.issue_client import Client, IssueRef

DONE = "Done"


def _failure(message: object) -> RuntimeError:
    active = issue_journal.current_request.get()
    retry = f" (retry with request ID {active.request_id})" if active else ""
    return RuntimeError(f"{message}{retry}")


def set_done(api: Client, ref: IssueRef, plan: StatusWrite, caller: str) -> None:
    """Set the status, then read back the native status and the Work project Status."""
    node_id = str(api.rest("GET", ref.path)["node_id"])
    try:
        native_status.apply_status(api, ref, node_id, plan, (DONE, caller))
    except RuntimeError as exc:
        raise _failure(exc) from exc


def set_closed_done(api: Client, ref: IssueRef, caller: str = "tbhbdev") -> None:
    """Set the status of an issue closed elsewhere to Done and read it back."""
    plan = native_status.plan_status(api, ref, DONE)
    set_done(api, ref, plan, caller)
