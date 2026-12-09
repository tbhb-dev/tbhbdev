"""Audit that open issue records carry the vault keys they should."""

import json
import sys
from typing import cast
lazy from pathlib import Path

from tbhbdev.content.model import split_issue_record

VAULT_RECORD_KEYS = frozenset(
    ["destination", "stack_on", "stack_reason", "needs", "blocked_by_unlinked"]
)


def _missing_record_keys(entry: dict[str, object]) -> tuple[str, list[str]] | None:
    issue_id = str(entry["id"])
    if entry.get("state", "open") != "open" or not entry.get("imported", True):
        return None
    vault = cast("dict[str, object]", entry.get("vault") or {})
    raw_body = entry.get("body")
    _, existing = split_issue_record("" if raw_body is None else str(raw_body))
    present = existing if isinstance(existing, dict) else {}
    missing = [
        k
        for k, v in vault.items()
        if k in VAULT_RECORD_KEYS and v is not None and k not in present
    ]
    return (issue_id, missing) if missing else None


def _load_record_findings(file: Path) -> list[tuple[str, list[str]]]:
    raw = cast("dict[str, object]", json.loads(file.read_text(encoding="utf-8")))
    raw_issues = cast("list[dict[str, object]]", raw["issues"])
    return [
        finding
        for entry in raw_issues
        if (finding := _missing_record_keys(entry)) is not None
    ]


def run(file: Path, prog: str) -> int:
    try:
        findings = _load_record_findings(file)
    except (
        OSError,
        UnicodeError,
        json.JSONDecodeError,
        TypeError,
        ValueError,
        KeyError,
        AttributeError,
    ) as exc:
        print(f"{prog}: cannot read issue records: {exc}", file=sys.stderr)
        return 2
    for issue_id, missing in findings:
        print(f"{issue_id}: {', '.join(missing)}")
    return 1 if findings else 0
