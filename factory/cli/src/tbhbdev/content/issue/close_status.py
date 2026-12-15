"""Set the matching native issue status when an issue closes, and read it back."""

from typing import TYPE_CHECKING

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import native_status
from tbhbdev.content.issue.native_status import StatusWrite
from tbhbdev.content.issue_client import CalledProcessError
from tbhbdev.content.model import Refused

if TYPE_CHECKING:
    from tbhbdev.content.issue_client import Client, IssueRef

DONE = "Done"
STEP = "set_work_status"
CLOSE_REASONS = {
    "completed": "completed",
    "not-planned": "not_planned",
    "duplicate": "duplicate",
}
_CLOSE_TARGETS: dict[str, tuple[str, str]] = {
    "completed": (DONE, "COMPLETED"),
    "not-planned": ("Not planned", "NOT_PLANNED"),
    "not_planned": ("Not planned", "NOT_PLANNED"),
    "duplicate": ("Duplicate", "DUPLICATE"),
}


def status_for_reason(reason: str) -> str:
    """Return the native planning status matching a close reason."""
    return _CLOSE_TARGETS[reason][0]


_REASON_FOR_STATE_REASON = {
    "COMPLETED": "completed",
    "NOT_PLANNED": "not-planned",
    "DUPLICATE": "duplicate",
}


def reason_for_state_reason(state_reason: object, fallback: str) -> str:
    """Return the CLI close reason matching a GraphQL stateReason, or fallback."""
    if isinstance(state_reason, str):
        return _REASON_FOR_STATE_REASON.get(state_reason, fallback)
    return fallback


def plan_close(api: Client, ref: IssueRef, reason: str) -> StatusWrite:
    """Look up the target native status id for a close reason."""
    status = status_for_reason(reason)
    return StatusWrite(native_status.status_option_id(api, ref.owner, status), None)


def _failure(
    message: object, *, error: type[RuntimeError] = RuntimeError
) -> RuntimeError:
    active = issue_journal.current_request.get()
    retry = f" (retry with request ID {active.request_id})" if active else ""
    return error(f"{message}{retry}")


def _set_and_verify(
    target: tuple[Client, IssueRef, str],
    plan: StatusWrite,
    ctx: tuple[str, str],
    errors: tuple[type[Exception], ...],
) -> None:
    api, ref, node_id = target
    try:
        native_status.apply_status(api, ref, node_id, plan, ctx)
        project_status = native_status.read_project_status(api, node_id)
    except errors as exc:
        raise _failure(exc) from exc
    if project_status != ctx[0]:
        msg = "GitHub issue read-back failed for Work project Status"
        raise _failure(msg)


def set_verified(
    api: Client, ref: IssueRef, node_id: str, plan: StatusWrite, ctx: tuple[str, str]
) -> None:
    """Set the status, then read back the native status and the Work project Status."""
    _set_and_verify((api, ref, node_id), plan, ctx, (CalledProcessError, RuntimeError))


def set_done(
    api: Client,
    ref: IssueRef,
    plan: StatusWrite,
    caller: str,
    *,
    reason: str = "completed",
) -> None:
    """Set the status, then read back native status, stateReason, and project Status."""
    status, expected_reason = _CLOSE_TARGETS[reason]
    node_id = str(api.rest("GET", ref.path)["node_id"])
    current_status, actual_reason = native_status.read_status_and_reason(api, ref)
    if actual_reason != expected_reason:
        msg = (
            "GitHub issue state_reason mismatch before setting status: "
            f"expected {expected_reason}, got {actual_reason}"
        )
        raise _failure(msg, error=Refused)
    current = native_status.StatusWrite(plan.status_id, current_status, expected_reason)
    _set_and_verify((api, ref, node_id), current, (status, caller), (RuntimeError,))


def set_closed_done(
    api: Client,
    ref: IssueRef,
    caller: str = "tbhbdev",
    *,
    reason: str = "completed",
) -> None:
    """Set the status of an issue closed elsewhere and read it back."""
    set_done(api, ref, plan_close(api, ref, reason), caller, reason=reason)
