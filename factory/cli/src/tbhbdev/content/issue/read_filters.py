# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Match issue rows against filters and select their output sections."""

from contextlib import suppress
from typing import TYPE_CHECKING, cast

from tbhbdev.content.model import split_issue_record

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from tbhbdev.support.json import Json


FILTERS = (
    "state",
    "type",
    "status",
    "priority",
    "label",
    "run",
    "pr",
    "query",
    "alias",
)
SECTIONS = ("body", "fields", "relations", "notes", "runs")


def matches(row: Json, filters: Mapping[str, str]) -> bool:
    """Match a row against the requested List filters."""
    if (alias := filters.get("alias")) is not None and not matches_alias(row, alias):
        return False
    raw_fields = row.get("fields")
    fields = raw_fields if isinstance(raw_fields, dict) else {}
    query = f"{row['title']}\n{row['body']}\n{fields.get('Name') or ''}"
    prs = cast("list[str]", row.get("pull_requests", []))
    values = {
        "state": [row["state"]],
        "type": [row.get("type")],
        "status": [fields.get("Work status")],
        "priority": [fields.get("Priority")],
        "label": cast("list[str]", row.get("labels", [])),
        "run": cast("list[str]", row.get("runs", [])),
        "pr": prs + [pr.rpartition("#")[2] for pr in prs],
    }
    return all(
        value.casefold() in query.casefold()
        if key == "query"
        else any(
            value.casefold() == str(candidate).casefold()
            for candidate in values[key]
            if candidate is not None
        )
        for key, value in filters.items()
        if key != "alias"
    )


def matches_alias(row: Json, reference: str) -> bool:
    """Match a stored issue name or an exact historical alias."""
    fields = row.get("fields")
    body = row.get("body")
    record = None
    if isinstance(body, str):
        # The snapshot stores the full body and hydrates GitHub fields separately.
        with suppress(TypeError, ValueError):
            _, record = split_issue_record(body)
    values = (record or {}) | (fields if isinstance(fields, dict) else {})
    aliases = values.get("aliases")
    return reference == values.get("Name") or (
        isinstance(aliases, list) and reference in aliases
    )


def project_sections(rows: list[Json], sections: Sequence[str]) -> list[Json]:
    """Return issue rows sorted by identity with only the selected fields."""
    keep = {"id", "address", "repo", "title", "state", "type", "revisions", "labels"}
    keep.update(sections)
    rows.sort(key=lambda row: (row["id"] is None, str(row["id"]), str(row["address"])))
    return [{key: value for key, value in row.items() if key in keep} for row in rows]
