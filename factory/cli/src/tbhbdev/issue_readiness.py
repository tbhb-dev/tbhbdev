"""Update issue Readiness from check results."""

from typing import TYPE_CHECKING

from tbhbdev.content import org_fields

if TYPE_CHECKING:
    from tbhbdev.content.issue_client import GhClient
    from tbhbdev.content.issues import IssueRef

# The issues app writes Initiative through Task issues only.
APP_TYPES = frozenset({"Initiative", "Epic", "Feature", "Defect", "Chore", "Task"})
HELD_READINESS = frozenset({"Parked", "Needs info"})


def set_readiness(
    ref: IssueRef, client: GhClient, issue: dict[str, object], *, passed: bool
) -> str | None:
    """Set Readiness to Ready or Draft unless closed or held, returning a warning."""
    target = "Ready" if passed else "Draft"
    fields = org_fields.read_org_fields(ref, client=client)
    current = fields.get("Readiness")
    held = current.value if current is not None else None
    if issue.get("state") == "closed":
        return "Readiness not set: the issue is closed."
    if held in HELD_READINESS:
        return f"Readiness not set: the issue is {held}."
    if current is not None and current.value == target:
        return None
    client.configure(f"{ref.owner}/{ref.repo}")
    org_fields.set_work_field(ref, "Readiness", target, org_fields, client=client)
    return None
