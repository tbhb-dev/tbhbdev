"""Issue staging and identity audit commands."""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, cast
from uuid import UUID

from tbhbdev import issue_import
lazy from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from collections.abc import Iterable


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


def _index[T](claims: Iterable[tuple[T, int]]) -> dict[T, set[int]]:
    rows: defaultdict[T, set[int]] = defaultdict(set)
    for key, row in claims:
        rows[key].add(row)
    return rows


def _sources(rows: set[int], names: list[str]) -> str:
    return ", ".join(sorted(names[row] for row in rows))


def check_ids(entries: list[dict[str, object]], id_map: dict[str, object]) -> int:
    """Report identities and aliases in one inventory of all record sources."""
    names = [_text(entry.get("name"), "record name") for entry in entries]
    values = [
        "" if value is None else _text(value, "record ID").strip()
        for value in (entry.get("id") for entry in entries)
    ]
    parsed = [_uuid(value) for value in values]
    ids = _index((id_, row) for row, id_ in enumerate(parsed) if id_ is not None)
    sources = _index((name, row) for row, name in enumerate(names))
    aliases = _index(
        (_text(alias, "alias name"), row)
        for row, entry in enumerate(entries)
        for alias in _array(entry.get("aliases", []), "record aliases")
    )
    mapped_ids = {
        alias: _text(value, "mapped ID").strip() for alias, value in id_map.items()
    }
    mapped_rows = {
        alias: ids.get(id_, set()) if id_ is not None else set()
        for alias, id_ in ((alias, _uuid(value)) for alias, value in mapped_ids.items())
    }
    for alias, rows in mapped_rows.items():
        # The persisted map also contains current names. A consistent entry
        # for a current name does not introduce a second name for that record.
        if alias in aliases or not rows.intersection(sources.get(alias, ())):
            aliases.setdefault(alias, set()).update(rows)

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
    for alias, rows in sorted(aliases.items()):
        candidates = rows.union(sources.get(alias, ()))
        if len(candidates) > 1:
            findings.append(f"Ambiguous alias {alias}: {_sources(candidates, names)}")
        elif alias in mapped_rows and not mapped_rows[alias]:
            details = [mapped_ids[alias], *(names[row] for row in candidates)]
            findings.append(f"Unresolved alias {alias}: {', '.join(details)}")
        else:
            (row,) = candidates
            if id_ := parsed[row]:
                report.append(f"Alias {alias}: {names[row]} ({id_})")
            else:
                findings.append(f"Unresolved alias {alias}: {names[row]}")

    for line in report:
        print(line)
    for finding in findings:
        print(finding, file=sys.stderr)
    return int(bool(findings))


def main(argv: list[str], prog: str) -> int:
    """Check staged blocks or IDs, or run an issue write or close."""
    if argv[:1] not in (["import"], ["ids"]):
        return close.main(["issue", *argv], prog=prog)
    parser = argparse.ArgumentParser(
        prog=prog, description="Work with issue drafts and IDs."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("import", help="Check staged issue blocks.")
    stage.add_argument("file", type=Path)
    stage.add_argument("--check", action="store_true", required=True)
    ids = commands.add_parser("ids", help="Audit the shared ID namespace.")
    ids_subcommands = ids.add_subparsers(required=True)
    audit = ids_subcommands.add_parser(
        "check",
        help="Report IDs and resolve aliases without writing anything.",
        description="Audit a JSON inventory of all issues, decisions, and memories.",
    )
    audit.add_argument(
        "file",
        type=Path,
        help="Inventory with entries (name, id, aliases) and an optional id_map.",
    )
    args = parser.parse_args(argv)
    if args.command == "ids":
        try:
            inventory = _object(
                json.loads(args.file.read_text(encoding="utf-8")), "inventory"
            )
            entries = _array(inventory.get("entries"), "entries")
            return check_ids(
                [_object(entry, "entry") for entry in entries],
                _object(inventory.get("id_map", {}), "id_map"),
            )
        except (OSError, TypeError, ValueError) as exc:
            print(f"{prog}: cannot read ID inventory: {exc}", file=sys.stderr)
            return 2
    try:
        blocks, findings = issue_import.read(args.file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        print(f"{prog}: cannot read issue blocks: {exc}", file=sys.stderr)
        return 2
    findings.extend(issue_import.check(blocks))
    for finding in findings:
        print(f"Refused {finding}", file=sys.stderr)
    for block in blocks.values():
        if issue_import.title_warning(block):
            print(f"Warning {block.id}: title shape", file=sys.stderr)
    if findings:
        return 1
    print(f"Checked {len(blocks)} issue blocks.")
    return 0
