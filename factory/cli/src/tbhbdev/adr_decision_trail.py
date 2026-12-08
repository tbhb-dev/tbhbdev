"""Index Decision rulings by month and export one Decision with its trail."""

from collections import defaultdict
from hashlib import sha256
from typing import TYPE_CHECKING

from tbhbdev.adr_decision import authority, load, visible_links, walk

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


def export_trail(rows: list[Json], ref: str) -> tuple[list[Json], list[Json]]:
    """Pick one Decision's rows with both ends of its links, and its authority."""
    rulings, endpoints = load(rows)
    graph, _ = visible_links(rulings, endpoints)
    start = [
        key
        for key, row in rulings.items()
        if ref.casefold() in {key.casefold(), str(row.issue["address"]).casefold()}
    ]
    reached, _ = walk(graph, start, 1)
    trail = [key for key in reached if key in rulings]
    wanted = {str(rulings[key].issue["address"]) for key in trail}
    wanted |= {
        key.removeprefix("issue:") for key in reached if key.startswith("issue:")
    }
    decisions: list[Json] = []
    for key in trail:
        row = rulings[key]
        basis = row.values.get("authority_basis")
        evidence = basis.get("evidence") if isinstance(basis, dict) else None
        if isinstance(evidence, str) and evidence.startswith("issue:"):
            wanted.add(evidence.removeprefix("issue:"))
        decisions.append(
            {
                "id": key,
                "address": row.issue["address"],
                "authority": authority(row.record, basis, endpoints)
                if row.record
                else "unknown",
                "evidence": evidence,
                "links": {n: sorted(ids) for n, ids in graph[key].items() if ids},
            }
        )
    return [row for row in rows if str(row["address"]) in wanted], decisions
