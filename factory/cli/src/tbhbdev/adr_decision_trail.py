"""Index Decision rulings by month and export one Decision with its trail."""

from collections import defaultdict
from hashlib import sha256
from typing import TYPE_CHECKING

from tbhbdev.adr_decision import (
    Links,
    Ruling,
    authority,
    load,
    visible_links,
    walk,
)

if TYPE_CHECKING:
    from tbhbdev.content_model import Json


def index_decisions(rows: list[Json]) -> tuple[str, dict[str, str]]:
    """Render the monthly index and the digest of each month's section."""
    rulings, endpoints = load(rows)
    graph, _ = visible_links(rulings, endpoints)
    decided = {
        key: (row, row.record) for key, row in rulings.items() if row.record is not None
    }
    months: dict[str, list[str]] = defaultdict(list)
    for key in sorted(decided, key=lambda k: (decided[k][1].dates.decided, k)):
        row, record = decided[key]
        links = ", ".join(
            f"{name} {target}"
            for name, ids in sorted(graph[key].items())
            for target in sorted(ids)
        )
        description = str(row.values.get("description") or row.issue["title"])
        cells = (key, str(row.issue["address"]), record.status, links, description)
        line = " | ".join(" ".join(c.split()).replace("|", r"\|") for c in cells)
        months[record.dates.decided[:7]].append(f"| {line} |")
    header = (
        "| ID | Issue | Status | Links | Description |\n| --- | --- | --- | --- | --- |"
    )
    sections = {
        month: f"## {month}\n\n{header}\n" + "\n".join(lines) + "\n"
        for month, lines in sorted(months.items())
    }
    digests = {m: sha256(s.encode()).hexdigest() for m, s in sections.items()}
    return "# Decision index\n\n" + "\n".join(sections.values()), digests


def _evidence(row: Ruling) -> object:
    basis = row.values.get("authority_basis")
    return basis.get("evidence") if isinstance(basis, dict) else None


def _references(row: Json) -> set[str]:
    keys = {str(row["address"])}
    if isinstance(fields := row.get("fields"), dict) and fields.get("ID"):
        keys.add(f"{fields['ID']}")
    return keys


def _decision(key: str, row: Ruling, links: Links, endpoints: set[str]) -> Json:
    basis = row.values.get("authority_basis")
    return {
        "id": key,
        "address": row.issue["address"],
        "authority": authority(row.record, basis, endpoints)
        if row.record
        else "unknown",
        "evidence": _evidence(row),
        "links": {name: sorted(ids) for name, ids in links.items() if ids},
    }


def export_trail(rows: list[Json], ref: str) -> tuple[list[Json], list[Json]]:
    """Pick one Decision's rows with both ends of its links, and its authority."""
    rulings, endpoints = load(rows)
    graph, _ = visible_links(rulings, endpoints)
    named = {ref.casefold()}
    start = [
        key
        for key, row in rulings.items()
        if named & {key.casefold(), str(row.issue["address"]).casefold()}
    ]
    reached, _ = walk(graph, start, 1)
    trail = [key for key in reached if key in rulings]
    cited = [_evidence(rulings[key]) for key in trail]
    wanted = {str(rulings[key].issue["address"]) for key in trail}
    wanted |= {
        str(key).removeprefix("issue:")
        for key in [*reached, *cited]
        if str(key).startswith("issue:")
    }
    decisions = [_decision(key, rulings[key], graph[key], endpoints) for key in trail]
    return [row for row in rows if _references(row) & wanted], decisions
