"""Read the legacy vault status fields of an issue block."""

from dataclasses import dataclass


@dataclass(frozen=True)
class LegacyNote:
    id: str
    type: str
    status: str
    merged_pr: bool = False
    ready: bool = False


FIELDS = {"status", "ready", "merged-pr"}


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
