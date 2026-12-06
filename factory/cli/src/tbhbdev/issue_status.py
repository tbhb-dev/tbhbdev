"""Map legacy vault statuses to Work status and keep the original spelling."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


@dataclass(frozen=True)
class LegacyNote:
    id: str
    type: str
    status: str
    merged_pr: bool = False
    ready: bool = False


@dataclass(frozen=True)
class StatusMapping:
    id: str
    work_status: str
    reason: str


def _map_status(note: LegacyNote) -> StatusMapping:
    match note.status:
        case "Open":
            status, reason = "Draft", "open note has not been refined"
        case "Unverified" if note.type != "Defect":
            status, reason = "Draft", "unverified note needs verification"
        case "Verified" if note.ready:
            status, reason = "Ready", "verified note passes the Ready gate"
        case "Verified":
            status, reason = "Draft", "verified note does not pass the Ready gate"
        case "Proposed":
            status, reason = "Draft", "proposal awaits a decision"
        case "Done" if note.merged_pr:
            status, reason = "Merged", "done note has a merged pull request"
        case "Done":
            status, reason = "Draft", "done note has no merged pull request"
        case _:
            message = f"unmapped legacy status for {note.id}: {note.status} {note.type}"
            raise ValueError(message)
    return StatusMapping(note.id, status, reason)


def map_statuses(
    notes: Sequence[LegacyNote],
) -> tuple[list[StatusMapping], dict[str, str]]:
    """Map legacy statuses to Work statuses and keep each original spelling."""
    return [_map_status(n) for n in notes], {n.id: n.status for n in notes}


def proposed_decisions(notes: Sequence[LegacyNote]) -> list[str]:
    """List Decision notes that are still Proposed."""
    return [n.id for n in notes if n.type == "Decision" and n.status == "Proposed"]
