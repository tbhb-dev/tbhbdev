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


class _FakeIssueClient:
    def __init__(
        self, issues: dict[str, dict[str, object]], *, on_get: object = None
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


def _setup_edit(
    mp: pytest.MonkeyPatch,
    tmp_path: Path,
    issues: dict[str, dict[str, object]],
    on_get: object = None,
) -> _FakeIssueClient:
    client = _FakeIssueClient(issues, on_get=on_get)

    def noop(*_a: object, **_kw: object) -> None:
        return None

    def tool(name: str, **_kw: object) -> str:
        return name

    mp.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    mp.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    mp.setattr("tbhbdev.issue_edit.GhClient", lambda: client)
    mp.setattr("tbhbdev.content.issues.root", lambda: tmp_path)
    mp.setattr("tbhbdev.content.issues.find_tool", tool)
    mp.setattr("tbhbdev.content.issues.secret_scan.scan", noop)
    mp.setattr(
        "tbhbdev.content.issue_edit.lint",
        lambda _text, kind: SimpleNamespace(
            refusals=(Finding("missing", "body", "bad"),)
            if kind == "initiative"
            else ()
        ),
    )
    return client


def _defect_fixture() -> dict[str, object]:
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


def _run_edit(cmdline: str) -> int:
    return cli.main(["issue", "edit", "example/demo#7", *cmdline.split()])


def test_edit_section_clear_fields_and_dry_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before, path = _defect_fixture(), "/repos/example/demo/issues/7"
    client = _setup_edit(monkeypatch, tmp_path, {path: copy.deepcopy(before)})
    assert _run_edit("--dry-run") == 0
    assert json.loads(capsys.readouterr().out)["changed_keys"] == []
    assert _run_edit("--title Export --title Export") == 0
    assert json.loads(capsys.readouterr().out)["changed_keys"] == ["title"]
    assert _run_edit("--title Export") == 0
    assert json.loads(capsys.readouterr().out)["changed_keys"] == []
    assert _run_edit("--title Dry --clear-field Severity --dry-run") == 0
    dry = json.loads(capsys.readouterr().out)
    assert (dry["dry_run"], dry["changed_keys"], dry["proposed_version"]) == (
        True,
        ["body", "title"],
        3,
    )
    assert (
        _run_edit(
            "--section Outcome=New. --section Notes=Added. "
            "--clear-field Severity --if-version 2"
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["changed_keys"] == ["body"]
    after = client.issues[path]
    assert "## Outcome\n\nNew.\n\n## Context\n\n```\n## Outcome\n```" in str(
        after["body"]
    )
    assert "## Notes\n\nAdded." in str(after["body"])
    assert '"Priority": "P1"' in str(after["body"])
    assert "Severity" not in str(after["body"])
    req_id = str(uuid.uuid4())
    assert (
        _run_edit(f"--title New --label bug --clear-assignees --request-id {req_id}")
        == 0
    )
    capsys.readouterr()
    assert (after["title"], after["labels"], after["assignees"]) == ("New", ["bug"], [])
    assert (
        _run_edit(f"--title New --label bug --clear-assignees --request-id {req_id}")
        == 0
    )
    capsys.readouterr()


def test_edit_refuses_invalid_type_race_and_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before, path = _defect_fixture(), "/repos/example/demo/issues/7"
    for extra, parent in (
        ("--type UnknownType", None),
        ("--type Feature", None),
        ("--type Feature", {"type": {"name": "Task"}}),
        ("--type Task", {"type": {"name": "Epic"}}),
        ("--type Initiative", None),
    ):
        item = copy.deepcopy(before)
        if extra == "--type Feature" and parent is None:
            item.pop("labels")
        issues: dict[str, dict[str, object]] = {path: item}
        if parent is not None:
            item["parent_issue_url"] = (
                "https://api.github.com/repos/example/demo/issues/2"
            )
            issues["/repos/example/demo/issues/2"] = dict[str, object](parent)
        client = _setup_edit(monkeypatch, tmp_path, issues)
        assert _run_edit(extra) == 1
        assert capsys.readouterr().out == ""
        assert not any(m == "PATCH" for m, _, _ in client.calls)
    valid_task = {
        **copy.deepcopy(before),
        "type": {"name": "Defect"},
        "body": "## Task\n\nDo it.\n",
    }
    _setup_edit(monkeypatch, tmp_path, {path: valid_task})
    assert _run_edit("--type Task --dry-run") == 0
    capsys.readouterr()

    _setup_edit(monkeypatch, tmp_path, {path: copy.deepcopy(before)})
    assert _run_edit("--title X --if-version 99") == 1
    gets = 0

    def race(p: str, store: dict[str, dict[str, object]]) -> None:
        nonlocal gets
        if p == path:
            gets += 1
            if gets == 2:
                store[p]["title"], store[p]["version"] = "Second writer won", 2

    racing = _setup_edit(
        monkeypatch, tmp_path, {path: copy.deepcopy(before)}, on_get=race
    )
    assert _run_edit("--title First --if-version 1") == 1
    assert "stale revision" in capsys.readouterr().err
    assert not any(m == "PATCH" for m, _, _ in racing.calls)
    assert cli.main(["issue", "edit", "bad", "--title", "X"]) == 64
    assert cli.main(["issue", "edit", "example/demo#7", "--field", "bad"]) == 64
    assert (
        cli.main(["issue", "edit", "example/demo#7", "--label", "a", "--clear-labels"])
        == 64
    )
    monkeypatch.setattr(
        "tbhbdev.content.issue_edit.edit_issue",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    assert _run_edit("--title X") == 2
    capsys.readouterr()
