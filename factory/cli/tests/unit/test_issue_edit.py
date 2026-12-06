import copy
import json
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING

from tbhbdev import cli
from tbhbdev.content_vet import Finding

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


class _FakeClient:
    def __init__(
        self, issues: dict[str, dict[str, object]], on_get: object = None
    ) -> None:
        self.calls: list[tuple[str, str, dict[str, object] | None]] = []
        self.issues, self._on_get = issues, on_get

    def rest(
        self, method: str, path: str, payload: dict[str, object] | None = None
    ) -> dict[str, object]:
        self.calls.append((method, path, payload))
        if method == "GET":
            if path == "/repos/example/demo":
                return {"full_name": "example/demo", "visibility": "private"}
            if callable(self._on_get):
                self._on_get(path, self.issues)
            return copy.deepcopy(self.issues[path])
        assert method == "PATCH"
        assert payload is not None
        cur = self.issues[path]
        for k, v in payload.items():
            cur[k] = {"name": v} if k == "type" and isinstance(v, str) else v
        if isinstance(ver := cur.get("version"), int):
            cur["version"] = ver + 1
        return copy.deepcopy(cur)


def _setup(
    mp: pytest.MonkeyPatch,
    tmp_path: Path,
    issues: dict[str, dict[str, object]],
    on_get: object = None,
) -> _FakeClient:
    client = _FakeClient(issues, on_get)
    mp.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    mp.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    mp.setattr("tbhbdev.issue_edit.GhClient", lambda: client)
    mp.setattr("tbhbdev.content.issues.root", lambda: tmp_path)
    mp.setattr("tbhbdev.content.issues.find_tool", lambda name, **_kw: name)
    mp.setattr("tbhbdev.content.issues.secret_scan.scan", lambda *_a, **_kw: None)
    mp.setattr(
        "tbhbdev.content.issue_edit.lint",
        lambda _t, kind: SimpleNamespace(
            refusals=(Finding("m", "b", "x"),) if kind == "initiative" else ()
        ),
    )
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


def _run(cmd: str) -> int:
    return cli.main(["issue", "edit", "example/demo#7", *cmd.split()])


def test_edit_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before, path = _defect(), "/repos/example/demo/issues/7"
    client = _setup(monkeypatch, tmp_path, {path: copy.deepcopy(before)})
    for cmd, keys in (
        ("--dry-run", []),
        ("--title Export", ["title"]),
        ("--title Export", []),
    ):
        assert _run(cmd) == 0
        assert json.loads(capsys.readouterr().out)["changed_keys"] == keys
    assert _run("--title Dry --clear-field Severity --dry-run") == 0
    dry = json.loads(capsys.readouterr().out)
    assert (dry["dry_run"], dry["changed_keys"], dry["proposed_version"]) == (
        True,
        ["body", "title"],
        3,
    )
    cmd = (
        "--section Outcome=New. --section Notes=Added. "
        "--clear-field Severity --if-version 2"
    )
    assert _run(cmd) == 0
    assert json.loads(capsys.readouterr().out)["changed_keys"] == ["body"]
    after = client.issues[path]
    for s in (
        "## Outcome\n\nNew.\n\n## Context\n\n```\n## Outcome\n```",
        "## Notes\n\nAdded.",
        '"Priority": "P1"',
    ):
        assert s in str(after["body"])
    assert "Severity" not in str(after["body"])
    req_id = str(uuid.uuid4())
    for _ in range(2):
        assert (
            _run(f"--title New --label bug --clear-assignees --request-id {req_id}")
            == 0
        )
        capsys.readouterr()
    assert (after["title"], after["labels"], after["assignees"]) == ("New", ["bug"], [])


def test_edit_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before, path = _defect(), "/repos/example/demo/issues/7"
    cases = (
        ("--type UnknownType", None),
        ("--type Feature", None),
        ("--type Feature", {"type": {"name": "Task"}}),
        ("--type Task", {"type": {"name": "Epic"}}),
        ("--type Initiative", None),
    )
    for extra, parent in cases:
        item = copy.deepcopy(before)
        if extra == "--type Feature" and parent is None:
            item.pop("labels")
        issues: dict[str, dict[str, object]] = {path: item}
        if parent is not None:
            item["parent_issue_url"] = (
                "https://api.github.com/repos/example/demo/issues/2"
            )
            issues["/repos/example/demo/issues/2"] = dict[str, object](parent)
        client = _setup(monkeypatch, tmp_path, issues)
        assert (_run(extra), capsys.readouterr().out) == (1, "")
        assert not any(m == "PATCH" for m, _, _ in client.calls)
    _setup(
        monkeypatch,
        tmp_path,
        {path: {**copy.deepcopy(before), "body": "## Task\n\nDo it.\n"}},
    )
    assert _run("--type Task --dry-run") == 0
    _setup(monkeypatch, tmp_path, {path: copy.deepcopy(before)})
    assert _run("--title X --if-version 99") == 1
    gets = 0

    def race(p: str, store: dict[str, dict[str, object]]) -> None:
        nonlocal gets
        if p == path and (gets := gets + 1) == 2:
            store[p]["title"], store[p]["version"] = "Second writer won", 2

    racing = _setup(monkeypatch, tmp_path, {path: copy.deepcopy(before)}, on_get=race)
    assert _run("--title First --if-version 1") == 1
    assert "stale revision" in capsys.readouterr().err
    assert not any(m == "PATCH" for m, _, _ in racing.calls)
    for bad in (
        ["bad", "--title", "X"],
        ["example/demo#7", "--field", "bad"],
        ["example/demo#7", "--label", "a", "--clear-labels"],
    ):
        assert cli.main(["issue", "edit", *bad]) == 64
    monkeypatch.setattr(
        "tbhbdev.content.issue_edit.edit_issue",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    assert _run("--title X") == 2
    capsys.readouterr()
