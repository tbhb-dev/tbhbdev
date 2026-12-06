import json
from dataclasses import dataclass, field
lazy from pathlib import Path

import pytest

from tbhbdev.content import issue_relationships as ir

type Call = tuple[str, str, ir.Json | None]
REF = ir.IssueRef("example", "demo", 7)
CHILD = ir.IssueRef("example", "other", 9)


@dataclass
class FakeClient:
    repos: dict[str, str] = field(
        default_factory=lambda: {
            "/repos/example/demo": "private",
            "/repos/example/other": "public",
        }
    )
    issues: dict[str, ir.Json] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: ir.Json | None = None) -> ir.Json:
        if method == "GET" and path in self.repos:
            self.reads.append(path)
            return {
                "visibility": self.repos[path],
                "full_name": path.removeprefix("/repos/"),
            }
        self.calls.append((method, path, payload))
        return {"id": 123, **self.issues.get(path, {})}

    def graphql(self, query: str, variables: ir.Json) -> ir.Json:
        raise AssertionError((query, variables))


@pytest.fixture(autouse=True)
def audit_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "audit.jsonl"
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(path))
    return path


def read_audit(path: Path) -> list[ir.Json]:
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.mark.parametrize(
    "case",
    [
        ("public", "private", "Initiative", "Epic"),
        ("private", "private", "Epic", "Feature"),
        ("private", "private", "Epic", "Research"),
        ("private", "public", "Feature", "Task"),
        ("private", "public", "Feature", "Defect"),
        ("private", "public", "Feature", "Chore"),
        ("private", "public", "Feature", "Spike"),
    ],
)
def test_link_sub_issue(case: tuple[str, str, str, str], audit_log: Path) -> None:
    parent_vis, child_vis, parent_type, child_type = case
    client = FakeClient(
        repos={
            "/repos/example/demo": parent_vis,
            "/repos/example/other": child_vis,
        },
        issues={
            REF.path: {"id": 456, "type": {"name": parent_type}},
            CHILD.path: {"type": {"name": child_type}},
        },
    )
    assert ir.link_sub_issue(REF, CHILD, client=client) is None
    assert client.calls == [
        ("GET", CHILD.path, None),
        ("GET", REF.path, None),
        ("POST", f"{REF.path}/sub_issues", {"sub_issue_id": 123}),
    ]
    assert client.reads == ["/repos/example/demo", "/repos/example/other"]
    (entry,) = read_audit(audit_log)
    assert (entry["verb"], entry["scan"], entry["caller"]) == (
        "link_sub_issue",
        "not-needed",
        "tbhbdev",
    )


def test_link_sub_issue_reuses_same_repo_visibility(audit_log: Path) -> None:
    child = ir.IssueRef("example", "demo", 9)
    client = FakeClient(issues={child.path: {"type": {"name": "Epic"}}})
    assert ir.link_sub_issue(REF, child, client=client, dry_run=True) == {
        "sub_issue_id": 123
    }
    assert client.calls == [("GET", child.path, None), ("GET", REF.path, None)]
    assert client.reads == ["/repos/example/demo"]
    assert not audit_log.exists()


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    ("parent", "child", "reason"),
    [
        (
            {"type": {"name": "Feature"}},
            {"type": {"name": child_type}},
            "Research can only have an Epic parent"
            if child_type == "Research"
            else f"a private parent cannot have a public {child_type} child",
        )
        for child_type in ("Initiative", "Epic", "Feature", "Research")
    ]
    + [
        (
            {"type": {"name": "Feature"}},
            child,
            "a public child of a private parent must have a recognized issue type",
        )
        for child in (
            {"title": "Child"},
            {"type": {"name": "Other"}},
            {"type": None, "title": "Child"},
        )
    ]
    + [
        (
            parent,
            {"type": {"name": "Task"}},
            "only a private Feature can have a public leaf child",
        )
        for parent in (
            {"type": {"name": "Epic"}},
            {"title": "Parent"},
            {"type": "Feature"},
            {"type": {"id": 456}},
            {"type": {"name": ["Feature"]}},
        )
    ],
)
def test_link_sub_issue_refuses_visibility(
    parent: ir.Json, child: ir.Json, reason: str, dry_run: bool, audit_log: Path
) -> None:
    client = FakeClient(issues={REF.path: parent, CHILD.path: child})
    with pytest.raises(ir.Refused) as exc:
        ir.link_sub_issue(REF, CHILD, client=client, dry_run=dry_run)
    assert str(exc.value) == (
        f"Cannot link example/other#9 under example/demo#7: {reason}"
    )
    assert client.calls == [("GET", CHILD.path, None), ("GET", REF.path, None)]
    assert client.reads == ["/repos/example/demo", "/repos/example/other"]
    assert not audit_log.exists()
