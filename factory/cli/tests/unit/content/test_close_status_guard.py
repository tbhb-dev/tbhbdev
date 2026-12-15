"""Guard every issue-closing write under src/tbhbdev through close_status.set_done."""

import re
from pathlib import Path

_CLOSE = re.compile(r'"state"\s*:\s*"closed"|closeIssue\(')
_ALLOW = frozenset({"content/issue_client.py", "testing/builders/snapshot_cases.py"})


def test_every_issue_close_write_routes_through_close_status_set_done() -> None:
    root = Path(__file__).resolve().parents[3] / "src" / "tbhbdev"
    hits = {
        p.relative_to(root).as_posix(): t
        for p in sorted(root.rglob("*.py"))
        if _CLOSE.search(t := p.read_text(encoding="utf-8"))
    }
    for r, t in hits.items():
        assert r in _ALLOW or "close_status.set_done" in t, r
    assert hits.keys() >= _ALLOW
