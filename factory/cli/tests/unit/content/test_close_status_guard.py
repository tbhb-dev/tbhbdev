"""Guard every issue-closing write under src/tbhbdev through close_status.set_done."""

import re
from pathlib import Path

_CLOSE_PATTERN = re.compile(r'"state"\s*:\s*"closed"|closeIssue\(')
_ALLOWLIST = {"content/issue_client.py", "testing/builders/snapshot_cases.py"}


def test_every_issue_close_write_routes_through_close_status_set_done() -> None:
    root = Path(__file__).resolve().parents[3] / "src" / "tbhbdev"
    matched = {
        p.relative_to(root).as_posix()
        for p in root.rglob("*.py")
        if _CLOSE_PATTERN.search(p.read_text(encoding="utf-8"))
    }
    violations = [
        r
        for r in sorted(matched - _ALLOWLIST)
        if "close_status.set_done" not in (root / r).read_text(encoding="utf-8")
    ]
    assert not violations, f"Must route through close_status.set_done: {violations}"
    assert matched >= _ALLOWLIST
