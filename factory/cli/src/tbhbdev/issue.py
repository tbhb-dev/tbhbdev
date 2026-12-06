"""Issue staging commands."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from tbhbdev import issue_import, issue_status
lazy from tbhbdev.pull_request import close


def _legacy_notes(
    blocks: dict[str, issue_import.Block],
) -> list[issue_status.LegacyNote]:
    return [
        issue_status.LegacyNote(
            block.id,
            block.type,
            block.status,
            merged_pr=block.merged_pr,
            ready=block.ready,
        )
        for block in blocks.values()
        if block.status
    ]


def main(argv: list[str], prog: str) -> int:
    """Check staged issue blocks, or run an issue write or close."""
    if argv[:1] != ["import"]:
        return close.main(["issue", *argv], prog=prog)
    parser = argparse.ArgumentParser(prog=prog, description="Work with issue drafts.")
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("import", help="Check staged issue blocks.")
    stage.add_argument("file", type=Path)
    stage.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args(argv)
    try:
        blocks, findings = issue_import.read(args.file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        print(f"{prog}: cannot read issue blocks: {exc}", file=sys.stderr)
        return 2
    findings.extend(issue_import.check(blocks))
    mapped: list[issue_status.StatusMapping] = []
    receipt: dict[str, str] = {}
    notes = _legacy_notes(blocks) if not findings else []
    if notes:
        try:
            mapped, receipt = issue_status.map_statuses(notes)
        except ValueError as exc:
            note_id = next(
                (note.id for note in notes if f"for {note.id}:" in str(exc)),
                "<status>",
            )
            findings.append(issue_import.Finding(note_id, str(exc)))
    for finding in findings:
        print(f"Refused {finding}", file=sys.stderr)
    for block in blocks.values():
        if issue_import.title_warning(block):
            print(f"Warning {block.id}: title shape", file=sys.stderr)
    if findings:
        return 1
    if notes:
        report = {
            "checked": len(blocks),
            "mappings": [asdict(entry) for entry in mapped],
            "receipt": receipt,
            "proposed_decisions": issue_status.proposed_decisions(notes),
        }
        print(json.dumps(report, indent=2))
    else:
        print(f"Checked {len(blocks)} issue blocks.")
    return 0
