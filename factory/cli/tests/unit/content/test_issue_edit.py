import json
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from tbhbdev.content import issue_journal
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content.issue_edit import IssueEdit, edit_issue
from tbhbdev.content_model import Refused
from tbhbdev.content_vet import Finding

if TYPE_CHECKING:
    from pathlib import Path


class _FakeClient:
    def __init__(
        self, issues: dict[str, dict[str, object]], on_get: object = None
    ) -> None:
        self.patched, self.issues, self._on_get = False, issues, on_get

    def rest(
        self, method: str, path: str, payload: dict[str, object] | None = None
    ) -> dict[str, object]:
        if method == "GET":
            if path == "/repos/example/demo":
                return {"full_name": "example/demo", "visibility": "private"}
            if callable(self._on_get):
                self._on_get(path, self.issues)
            return json.loads(json.dumps(self.issues[path]))
        assert method == "PATCH"
        assert payload is not None
        self.patched, cur = True, self.issues[path]
        for k, v in payload.items():
            cur[k] = {"name": v} if k == "type" and isinstance(v, str) else v
        if isinstance(ver := cur.get("version"), int):
            cur["version"] = ver + 1
        return json.loads(json.dumps(cur))


def _setup(
    mp: pytest.MonkeyPatch,
    tmp_path: Path,
    issues: dict[str, dict[str, object]],
    on_get: object = None,
) -> _FakeClient:
    client = _FakeClient(issues, on_get)
    mp.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    mp.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    for target, val in (
        ("tbhbdev.content.issues.root", lambda: tmp_path),
        ("tbhbdev.content.issues.find_tool", lambda name, **_kw: name),
        ("tbhbdev.content.issues.secret_scan.scan", lambda *_a, **_kw: None),
        (
            "tbhbdev.content.issue_edit.lint",
            lambda _t, kind: SimpleNamespace(
                refusals=(Finding("m", "b", "x"),) if kind == "initiative" else ()
            ),
        ),
    ):
        mp.setattr(target, val)
    return client


def _defect() -> dict[str, object]:
    body = (
        "## Outcome\n\nOld.\n\n## Context\n\n```\n## Outcome\n```\n\n"
        '```json tbhbdev-record\n{"version": 1, '
        '"values": {"Severity": "SEV2", "Priority": "P1"}}\n```\n'
    )
    return {
        "number": 7,
        "title": "Export fails",
        "type": {"name": "Defect"},
        "labels": [{"name": "area:cli"}],
        "assignees": [{"login": "alice"}],
        "version": 1,
        "body": body,
    }


def test_edit_issue_sections_fields_and_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref, path = IssueRef("example", "demo", 7), "/repos/example/demo/issues/7"
    client = _setup(monkeypatch, tmp_path, {path: _defect()})
    assert (
        edit_issue(ref, IssueEdit(), client=client, dry_run=True)["changed_keys"] == []
    )
    assert edit_issue(ref, IssueEdit(), client=client)["changed_keys"] == []
    assert edit_issue(ref, IssueEdit(title="Export"), client=client)[
        "changed_keys"
    ] == ["title"]
    dry = edit_issue(
        ref,
        IssueEdit(title="Dry", clear_fields=("Severity",)),
        client=client,
        dry_run=True,
    )
    assert (dry["dry_run"], dry["changed_keys"], dry["proposed_version"]) == (
        True,
        ["body", "title"],
        3,
    )
    res = edit_issue(
        ref,
        IssueEdit(
            sections={"Outcome": "New.", "Notes": "Added."},
            clear_fields=("Severity",),
            expected_version=2,
        ),
        client=client,
    )
    assert res["changed_keys"] == ["body"]
    after = client.issues[path]
    assert all(
        s in str(after["body"])
        for s in (
            "## Outcome\n\nNew.\n\n## Context\n\n```\n## Outcome\n```",
            "## Notes\n\nAdded.",
            '"Priority": "P1"',
        )
    )
    assert "Severity" not in str(after["body"])
    req_id, pre_req = str(uuid.uuid4()), json.loads(json.dumps(after))
    patch = IssueEdit(
        title="New", labels=("bug",), assignees=(), fields={"Severity": "SEV1"}
    )
    with issue_journal.IssueJournal().request(req_id):
        edit_issue(ref, patch, client=client)
    assert (after["title"], after["labels"], after["assignees"]) == ("New", ["bug"], [])
    assert '"Severity": "SEV1"' in str(after["body"])
    replay_client = _FakeClient({path: pre_req})
    with issue_journal.IssueJournal().request(req_id):
        assert edit_issue(ref, patch, client=replay_client)["version"] == 3
    assert not replay_client.patched


def test_edit_issue_refusals_and_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref, path, before = (
        IssueRef("example", "demo", 7),
        "/repos/example/demo/issues/7",
        _defect(),
    )
    for itype, parent in (
        ("UnknownType", None),
        ("Feature", None),
        ("Feature", {"type": {"name": "Task"}}),
        ("Task", {"type": {"name": "Epic"}}),
        ("Initiative", None),
    ):
        item = json.loads(json.dumps(before))
        if itype == "Feature" and parent is None:
            item.pop("labels")
        issues: dict[str, dict[str, object]] = {path: item}
        if parent is not None:
            item["parent_issue_url"] = (
                "https://api.github.com/repos/example/demo/issues/2"
            )
            issues["/repos/example/demo/issues/2"] = dict[str, object](parent)
        client = _setup(monkeypatch, tmp_path, issues)
        with pytest.raises(Refused):
            edit_issue(ref, IssueEdit(issue_type=itype), client=client)
        assert not client.patched
    task_item = {
        **before,
        "body": "## Task\n\nDo it.\n",
        "parent_issue_url": "https://api.github.com/repos/example/demo/issues/2",
    }
    c_ok = _setup(
        monkeypatch,
        tmp_path,
        {
            path: task_item,
            "/repos/example/demo/issues/2": {"type": {"name": "Feature"}},
        },
    )
    assert edit_issue(ref, IssueEdit(issue_type="Task"), client=c_ok, dry_run=True)[
        "changed_keys"
    ] == ["type"]
    c_ver = _setup(monkeypatch, tmp_path, {path: json.loads(json.dumps(before))})
    with pytest.raises(issue_journal.JournalConflict):
        edit_issue(ref, IssueEdit(title="X", expected_version=99), client=c_ver)
    gets = 0

    def race(p: str, store: dict[str, dict[str, object]]) -> None:
        nonlocal gets
        if p == path and (gets := gets + 1) == 2:
            store[p]["title"], store[p]["version"] = "Second writer won", 2

    racing = _setup(
        monkeypatch, tmp_path, {path: json.loads(json.dumps(before))}, on_get=race
    )
    with pytest.raises(issue_journal.JournalConflict):
        edit_issue(ref, IssueEdit(title="First", expected_version=1), client=racing)
    assert not racing.patched
