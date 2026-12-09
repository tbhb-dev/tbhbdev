"""Map legacy vault statuses to Work status and keep the original spelling."""

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

lazy from tbhbdev.support.json import JSON


@dataclass(frozen=True)
class LegacyNote:
    id: str
    type: str
    status: str
    merged_pr: bool = False
    ready: bool = False


FIELDS = {"status", "ready", "merged-pr"}


class UnmappedStatusError(ValueError):
    def __init__(self, note: LegacyNote) -> None:
        super().__init__(
            f"unmapped legacy status for {note.id}: {note.status} {note.type}"
        )
        self.note_id = note.id


@dataclass(frozen=True)
class StatusMapping:
    id: str
    work_status: str
    reason: str


def _flag(field: str, fields: dict[str, list[str]]) -> bool:
    value = fields.get(field, ["false"])[0]
    if value not in {"true", "false"}:
        message = f"{field} must be true or false"
        raise ValueError(message)
    return value == "true"


def parse(id_: str, type_: str, fields: dict[str, list[str]]) -> LegacyNote | None:
    """Read the legacy status fields of one block, if it has a status."""
    merged_pr, ready = _flag("merged-pr", fields), _flag("ready", fields)
    if status := fields.get("status", [""])[0]:
        return LegacyNote(id_, type_, status, merged_pr=merged_pr, ready=ready)
    return None


def _map_status(note: LegacyNote) -> StatusMapping:
    match note.status:
        case "Open":
            work_status, reason = "Draft", "open note has not been refined"
        case "Unverified" if note.type != "Defect":
            work_status, reason = "Draft", "unverified note needs verification"
        case "Verified" if note.ready:
            work_status, reason = "Ready", "verified note passes the Ready gate"
        case "Verified":
            work_status, reason = "Draft", "verified note does not pass the Ready gate"
        case "Proposed":
            work_status, reason = "Draft", "proposal awaits a decision"
        case "Done" if note.merged_pr:
            work_status, reason = "Merged", "done note has a merged pull request"
        case "Done":
            work_status, reason = "Draft", "done note has no merged pull request"
        case _:
            raise UnmappedStatusError(note)
    return StatusMapping(note.id, work_status, reason)


def map_statuses(
    notes: Sequence[LegacyNote],
) -> tuple[list[StatusMapping], dict[str, str]]:
    """Map legacy statuses to Work statuses and keep each original spelling."""
    return [_map_status(n) for n in notes], {n.id: n.status for n in notes}


def proposed_decisions(notes: Sequence[LegacyNote]) -> list[str]:
    """List Decision notes that are still Proposed."""
    return [n.id for n in notes if n.type == "Decision" and n.status == "Proposed"]


def report(checked: int, notes: Sequence[LegacyNote]) -> JSON:
    """Build the import check report for blocks that carry a legacy status."""
    mapped, receipt = map_statuses(notes)
    return {
        "checked": checked,
        "mappings": [asdict(entry) for entry in mapped],
        "receipt": receipt,
        "proposed_decisions": proposed_decisions(notes),
    }
