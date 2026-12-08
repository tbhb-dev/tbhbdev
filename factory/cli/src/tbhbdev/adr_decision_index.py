"""Index and export the visible Decision rulings."""

import hashlib
import json
import re
from collections import defaultdict
from typing import TYPE_CHECKING

from tbhbdev.adr_decision import (
    Links,
    Ruling,
    authority,
    finding,
    load,
    select,
    visible_links,
    walk,
)

if TYPE_CHECKING:
    import argparse

    from tbhbdev.content_model import Json


_MONTH = re.compile(r"^(?=## )", re.MULTILINE)


def _month_blocks(
    rulings: dict[str, Ruling], graph: dict[str, Links]
) -> dict[str, str]:
    placed = sorted(
        (row.record.dates.decided, key) for key, row in rulings.items() if row.record
    )
    months: dict[str, list[str]] = defaultdict(list)
    for decided, key in placed:
        row = rulings[key]
        text = " ".join(str(row.values.get("description") or "").split())
        links = ", ".join(
            f"{name} {' '.join(sorted(ids))}"
            for name, ids in sorted(graph[key].items())
            if ids
        )
        line = f"- {decided[:10]} [{key}]: {row.issue['title']}"
        months[decided[:7]].append(
            line + (f" - {text}" if text else "") + (f" ({links})" if links else "")
        )
    return {m: f"## {m}\n\n" + "\n".join(lines) for m, lines in months.items()}


def index_rulings(rows: list[Json], args: argparse.Namespace) -> Json:
    """Rewrite the monthly index, or with ``--check`` report the months that drift."""
    rulings, endpoints = load(rows)
    graph, _ = visible_links(rulings, endpoints)
    blocks = _month_blocks(rulings, graph)
    text = "# Decision index\n\n" + "\n\n".join(blocks.values()) + "\n"
    current = args.file.read_text("utf-8") if args.file.exists() else ""
    held = {
        part.split("\n", 1)[0][3:]: part.strip() for part in _MONTH.split(current)[1:]
    }
    stale = sorted(
        m for m in blocks.keys() | held.keys() if blocks.get(m) != held.get(m)
    )
    if text != current and not stale:
        stale = ["index"]
    if text != current and not args.check:
        args.file.write_text(text, "utf-8")
    drift = stale if args.check else []
    return {
        "months": {
            m: hashlib.sha256(b.encode()).hexdigest() for m, b in blocks.items()
        },
        "findings": [
            finding("error", m, "index-drift", "the index differs from the rulings")
            for m in drift
        ],
    }


def _entry(key: str, row: Ruling, links: Links, endpoints: set[str]) -> Json:
    basis = row.values.get("authority_basis")
    return {
        "address": row.issue["address"],
        "title": row.issue["title"],
        "state": row.issue["state"],
        "body": row.body,
        "decision": {
            "id": key,
            "authority": authority(row.record, basis, endpoints)
            if row.record
            else "unknown",
            "authority_basis": basis,
            "evidence": list(row.record.basis) if row.record else [],
            "links": {name: sorted(ids) for name, ids in links.items() if ids},
            "history": row.issue.get("comments", []),
        },
    }


def export_rulings(rows: list[Json], args: argparse.Namespace) -> Json:
    """Bundle the named ruling and the rulings it links to, or every ruling."""
    rulings, endpoints = load(rows)
    graph, _ = visible_links(rulings, endpoints)
    keys = list(rulings)
    problems: list[str] = []
    if args.term is not None:
        keys = select(rulings, args)
        if keys:
            keys = [key for key in walk(graph, keys, 1)[0] if key in rulings]
        else:
            problems.append(f"no Decision matches {args.term}")
    mark = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    return {
        "watermarks": {"start": mark, "end": mark},
        "complete": not problems,
        "problems": problems,
        "removed": [],
        "issues": [_entry(k, rulings[k], graph[k], endpoints) for k in sorted(keys)],
    }
