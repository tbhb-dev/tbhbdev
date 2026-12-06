import subprocess
from typing import TYPE_CHECKING, override

import pytest
from unit.content.test_issues import CHILD, REF, RecordingClient

from tbhbdev.content import issues as cw

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def audit_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))


def test_link_issue_refuses_second_parent() -> None:
    client = RecordingClient(
        issues={
            REF.path: {"id": 107, "type": {"name": "Feature"}},
            CHILD.path: {
                "id": 109,
                "type": {"name": "Task"},
                "parent": {"id": 999, "number": 1},
            },
        }
    )
    with pytest.raises(cw.Refused, match="already has a parent"):
        cw.link_issue(CHILD, REF, "parent", client=client)


def test_link_issue_cross_repo_dependency_visibility() -> None:
    public_issue = cw.IssueRef("example", "other", 9)
    private_issue = cw.IssueRef("example", "demo", 7)
    client = RecordingClient(
        visibility="private",
        other_visibility="public",
        issues={
            private_issue.path: {"id": 107, "type": {"name": "Task"}},
            public_issue.path: {"id": 109, "type": {"name": "Task"}},
        },
    )
    with pytest.raises(cw.Refused, match="public issue"):
        cw.link_issue(public_issue, private_issue, "blocked-by", client=client)

    allowed = cw.link_issue(
        private_issue, public_issue, "blocked-by", client=client, dry_run=True
    )
    assert allowed["forward"] == {
        "from": "example/demo#7",
        "to": "example/other#9",
        "edge": "blocked_by",
    }


def test_link_issue_refuses_unreadable_endpoint() -> None:
    class FailingClient(RecordingClient):
        @override
        def rest(
            self, method: str, path: str, payload: cw.Json | None = None
        ) -> cw.Json:
            if path == CHILD.path:
                raise subprocess.CalledProcessError(1, "gh", stderr="Not Found")
            return super().rest(method, path, payload)

    client = FailingClient(issues={REF.path: {"id": 107, "type": {"name": "Task"}}})
    with pytest.raises(cw.Refused, match="cannot read endpoint"):
        cw.link_issue(REF, CHILD, "blocked-by", client=client)


def test_link_issue_pr_prerequisite_and_related_distinct() -> None:
    pr_path = "/repos/example/demo/pulls/12"
    pr_ref = cw.IssueRef("example", "demo", 12)
    client = RecordingClient(
        issues={
            REF.path: {"id": 107, "type": {"name": "Task"}},
            pr_path: {"id": 512, "state": "closed", "merged": False, "merged_at": None},
        }
    )
    with pytest.raises(cw.Refused, match="only a merge satisfies a PR prerequisite"):
        cw.link_issue(REF, pr_ref, "pr", client=client)

    client.issues[pr_path] = {"id": 512, "state": "open", "merged": False}
    pr_result = cw.link_issue(REF, pr_ref, "pr", client=client, dry_run=True)
    related_result = cw.link_issue(REF, CHILD, "related", client=client, dry_run=True)
    assert pr_result["kind"] == "pr_prerequisite"
    assert pr_result["satisfied"] is False
    assert related_result["kind"] == "related"
    assert pr_result["kind"] != related_result["kind"]

    client.issues[pr_path] = {
        "id": 512,
        "state": "closed",
        "merged": True,
        "merged_at": "2026-12-06T00:00:00Z",
    }
    merged_result = cw.link_issue(REF, pr_ref, "pr", client=client, dry_run=True)
    assert merged_result["satisfied"] is True


def test_link_issue_checks_version_types_depth_cycles_and_child_limit() -> None:
    client = RecordingClient(
        issues={
            REF.path: {"id": 107, "version": 2, "type": {"name": "Feature"}},
            CHILD.path: {"id": 109, "version": 1, "type": {"name": "Task"}},
        }
    )
    with pytest.raises(cw.Refused, match="version mismatch"):
        cw.link_issue(CHILD, REF, "parent", if_version=9, client=client)

    client.issues[CHILD.path] = {"id": 109, "type": {"name": "Initiative"}}
    with pytest.raises(cw.Refused, match="Initiative cannot have a parent"):
        cw.link_issue(CHILD, REF, "parent", client=client)

    client.issues[CHILD.path] = {"id": 109, "type": {"name": "Epic"}}
    with pytest.raises(cw.Refused, match="Epic requires an Initiative parent"):
        cw.link_issue(CHILD, REF, "parent", client=client)

    client.issues[REF.path] = {
        "id": 107,
        "type": {"name": "Feature"},
        "sub_issues_summary": {"total": 100},
    }
    client.issues[CHILD.path] = {"id": 109, "type": {"name": "Task"}}
    with pytest.raises(cw.Refused, match="child limit"):
        cw.link_issue(CHILD, REF, "parent", client=client)

    deep: cw.Json = {"id": 1, "type": {"name": "Initiative"}}
    for idx in range(2, 9):
        deep = {"id": idx, "parent": deep}
    client.issues[REF.path] = {"id": 107, "type": {"name": "Feature"}, "parent": deep}
    with pytest.raises(cw.Refused, match="maximum depth"):
        cw.link_issue(CHILD, REF, "parent", client=client)

    client.issues[REF.path] = {
        "id": 107,
        "type": {"name": "Feature"},
        "parent": {"id": 109},
    }
    with pytest.raises(cw.Refused, match="parent cycle"):
        cw.link_issue(CHILD, REF, "parent", client=client)

    client.issues[REF.path] = {"id": 107, "type": {"name": "Task"}}
    client.issues[CHILD.path] = {
        "id": 109,
        "type": {"name": "Task"},
        "blocked_by": [{"id": 107, "number": 7}],
    }
    with pytest.raises(cw.Refused, match="dependency cycle"):
        cw.link_issue(REF, CHILD, "blocked-by", client=client)


def test_link_issue_dependency_directions_and_duplicate_target() -> None:
    same_a = cw.IssueRef("example", "demo", 7)
    same_b = cw.IssueRef("example", "demo", 9)
    client = RecordingClient(
        issues={
            same_a.path: {"id": 107, "type": {"name": "Task"}},
            same_b.path: {"id": 109, "type": {"name": "Task"}},
        }
    )
    by_res = cw.link_issue(same_a, same_b, "blocked-by", client=client, dry_run=True)
    blocking_res = cw.link_issue(
        same_b, same_a, "blocking", client=client, dry_run=True
    )
    assert by_res["forward"] == blocking_res["forward"]
    assert by_res["inverse"] == blocking_res["inverse"]
    assert by_res["direction"] == "blocked-by"
    assert blocking_res["direction"] == "blocking"
    assert by_res["endpoints"] == {
        "source": {"ref": "example/demo#7", "id": 107},
        "target": {"ref": "example/demo#9", "id": 109},
    }

    dup_set = cw.link_issue(same_a, same_b, "duplicate-of", client=client)
    assert dup_set["action"] == "set"
    assert dup_set["forward"] == {
        "from": "example/demo#7",
        "to": "example/demo#9",
        "edge": "duplicate_of",
    }
    assert (
        "PATCH",
        same_a.path,
        {"state": "closed", "state_reason": "duplicate"},
    ) in client.calls

    dup_rm = cw.link_issue(same_a, same_b, "duplicate-of", remove=True, client=client)
    assert dup_rm["action"] == "remove"
    assert ("PATCH", same_a.path, {"state": "open"}) in client.calls
