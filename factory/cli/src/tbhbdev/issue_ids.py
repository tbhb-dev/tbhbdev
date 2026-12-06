"""Audit the shared ID namespace of issues, decisions, and memories."""

import json
import sys
from collections import defaultdict
from typing import TYPE_CHECKING, cast
from uuid import UUID

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path


def _object(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        message = f"{label} must be a JSON object"
        raise TypeError(message)
    return cast("dict[str, object]", value)


def _array(value: object, label: str) -> list[object]:
    if not isinstance(value, list):
        message = f"{label} must be a JSON array"
        raise TypeError(message)
    return cast("list[object]", value)


def _text(value: object, label: str) -> str:
    if not isinstance(value, str):
        message = f"{label} must be a string"
        raise TypeError(message)
    return value


def _uuid(value: str) -> UUID | None:
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    return parsed if parsed.version in (4, 7) else None


def _index[T](claims: Iterable[tuple[int, T]]) -> dict[T, set[int]]:
    rows: defaultdict[T, set[int]] = defaultdict(set)
    for row, key in claims:
        rows[key].add(row)
    return rows


def _sources(rows: set[int], names: list[str]) -> str:
    return ", ".join(sorted(names[row] for row in rows))


def report_aliases(
    entries: list[dict[str, object]],
    names: list[str],
    parsed: list[UUID | None],
    ids: dict[UUID, set[int]],
    id_map: dict[str, object],
) -> tuple[list[str], list[str]]:
    """Resolve historical and declared aliases against the same records."""
    aliases = _index(
        (row, _text(alias, "alias name"))
        for row, entry in enumerate(entries)
        for alias in _array(entry.get("aliases", []), "record aliases")
    )
    sources = _index(enumerate(names))
    unmatched_ids = {}
    for alias, value in id_map.items():
        raw_id = _text(value, "mapped ID").strip()
        id_ = _uuid(raw_id)
        rows = ids.get(id_, set()) if id_ is not None else set()
        if not rows:
            unmatched_ids[alias] = raw_id
        # A consistent mapping for a current name does not introduce an alias.
        if alias in aliases or not rows.intersection(sources.get(alias, ())):
            aliases.setdefault(alias, set()).update(rows)
    report = []
    findings = []
    for alias, claimed_rows in sorted(aliases.items()):
        rows = claimed_rows.union(sources.get(alias, ()))
        match list(rows):
            case []:
                findings.append(f"Unresolved alias {alias}: {unmatched_ids[alias]}")
            case [row] if alias in unmatched_ids:
                findings.append(
                    f"Unresolved alias {alias}: {unmatched_ids[alias]}, {names[row]}"
                )
            case [row] if parsed[row] is None:
                findings.append(f"Unresolved alias {alias}: {names[row]}")
            case [row]:
                report.append(f"Alias {alias}: {names[row]} ({parsed[row]})")
            case _:
                findings.append(f"Ambiguous alias {alias}: {_sources(rows, names)}")
    return report, findings


def check_ids(entries: list[dict[str, object]], id_map: dict[str, object]) -> int:
    """Report identities and aliases in one inventory of all record sources."""
    names = [_text(entry.get("name"), "record name") for entry in entries]
    values = [
        "" if (value := entry.get("id")) is None else _text(value, "record ID").strip()
        for entry in entries
    ]
    parsed = list(map(_uuid, values))
    ids = _index((row, id_) for row, id_ in enumerate(parsed) if id_ is not None)
    alias_report, alias_findings = report_aliases(entries, names, parsed, ids, id_map)
    report = []
    findings = [
        f"Invalid ID {value}: {name}" if value else f"Blank ID: {name}"
        for name, value, id_ in zip(names, values, parsed, strict=True)
        if id_ is None
    ]
    for id_, rows in sorted(ids.items()):
        owners = _sources(rows, names)
        report.append(f"UUID v{id_.version} {id_}: {owners}")
        if len(rows) > 1:
            findings.append(f"Duplicate ID {id_}: {owners}")
    findings.extend(alias_findings)
    sys.stdout.writelines(f"{line}\n" for line in report + alias_report)
    sys.stderr.writelines(f"{line}\n" for line in findings)
    return int(bool(findings))


def run(file: Path, prog: str) -> int:
    """Read an ID inventory JSON file and audit its IDs and aliases."""
    try:
        inventory = _object(json.loads(file.read_text(encoding="utf-8")), "inventory")
        entries = _array(inventory.get("entries"), "entries")
        return check_ids(
            [_object(entry, "entry") for entry in entries],
            _object(inventory.get("id_map", {}), "id_map"),
        )
    except (OSError, TypeError, ValueError) as exc:
        print(f"{prog}: cannot read ID inventory: {exc}", file=sys.stderr)
        return 2
