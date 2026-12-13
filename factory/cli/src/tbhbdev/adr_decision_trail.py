"""Index Decision rulings by month."""

from collections import defaultdict
from hashlib import sha256
from typing import TYPE_CHECKING

from tbhbdev.adr_decision import load, visible_links

if TYPE_CHECKING:
    from tbhbdev.support.json import Json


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
