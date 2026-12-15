"""Set the native issue status to Done when an issue closes, and read it back."""

from subprocess import CalledProcessError
from typing import TYPE_CHECKING

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import native_status

if TYPE_CHECKING:
    from tbhbdev.content.issue.native_status import StatusWrite
    from tbhbdev.content.issue_client import Client, IssueRef

DONE = "Done"
STEP = "set_work_status"


def _failure(message: object) -> RuntimeError:
    active = issue_journal.current_request.get()
    retry = f" (retry with request ID {active.request_id})" if active else ""
    return RuntimeError(f"{message}{retry}")


def set_verified(
    api: Client, ref: IssueRef, node_id: str, plan: StatusWrite, ctx: tuple[str, str]
) -> None:
    """Set the status, then read back the native status and the Work project Status."""
    try:
        native_status.apply_status(api, ref, node_id, plan, ctx)
        project_status = native_status.read_project_status(api, node_id)
    except (CalledProcessError, RuntimeError) as exc:
        raise _failure(exc) from exc
    if project_status != ctx[0]:
        msg = "GitHub issue read-back failed for Work project Status"
        raise _failure(msg)


def set_done(
    api: Client,
    ref: IssueRef,
    plan: StatusWrite,
    caller: str,
    *,
    node_id: str | None = None,
) -> None:
    """Set Done and verify both status surfaces."""
    node_id = node_id or str(api.rest("GET", ref.path)["node_id"])
    set_verified(api, ref, node_id, plan, (DONE, caller))


def set_closed_done(api: Client, ref: IssueRef, caller: str = "tbhbdev") -> None:
    """Set the status of an issue closed elsewhere to Done and read it back."""
    plan = native_status.plan_status(api, ref, DONE)
    set_done(api, ref, plan, caller)
