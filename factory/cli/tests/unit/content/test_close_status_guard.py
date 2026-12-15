"""Guard every issue-closing write under src/tbhbdev through close_status.set_done."""

import re
from pathlib import Path

_CLOSE_PATTERN = re.compile(r'"state"\s*:\s*"closed"|closeIssue\(')

# Paths relative to factory/cli/src/tbhbdev that match the pattern without
# performing a live issue close.
_ALLOWLIST: dict[str, str] = {
    "content/issue_client.py": (
        "Lists GraphQL mutation names in _MUTATIONS to classify writes."
    ),
    "testing/builders/snapshot_cases.py": (
        "Builds synthetic issue patch payloads for unit test fixtures."
    ),
}


def test_every_issue_close_write_routes_through_close_status_set_done() -> None:
    root = Path(__file__).resolve().parents[3] / "src" / "tbhbdev"
    files = sorted(root.rglob("*.py"))
    assert files
    violations: list[str] = []
    matched: set[str] = set()
    for path in files:
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        if not _CLOSE_PATTERN.search(text):
            continue
        matched.add(rel)
        if rel in _ALLOWLIST:
            continue
        if "close_status.set_done" not in text:
            violations.append(rel)
    assert not violations, (
        f"Issue close writes must route through close_status.set_done: {violations}"
    )
    assert set(_ALLOWLIST) <= matched
