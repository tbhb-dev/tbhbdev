import copy
import json
import uuid
from typing import TYPE_CHECKING, cast

import pytest
lazy import pytest_mock

from tbhbdev import cli
from tbhbdev.content import org_fields as of
from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue.edit import IssueEdit, edit_issue
from tbhbdev.content.issue_client import IssueRef
from tbhbdev.content.model import Refused
from tbhbdev.testing.files import read_jsonl
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from pathlib import Path
    from types import SimpleNamespace


@pytest.mark.parametrize("dry_run", [False, True])
def test_issue_edit_calls_edit_issue(
    dry_run: bool,
    mocker: pytest_mock.MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[tuple[SimpleNamespace, SimpleNamespace, bool]] = []

    def fake(
        ref: SimpleNamespace, patch: SimpleNamespace, **kwargs: object
    ) -> dict[str, object]:
        calls.append((ref, patch, bool(kwargs["dry_run"])))
        return {"dry_run": kwargs["dry_run"], "issue": ref.issue_id}

    mocker.patch("tbhbdev.issue.edit.edit_issue", autospec=True, side_effect=fake)
    argv = ["issue", "edit", "o/r#7", "--title", "New", "--section", "Outcome=Done."]
    argv += [
        "--field",
        "Work type=Planned",
        "--clear-field",
        "Severity",
        "--if-version",
        "3",
    ]
    code = cli.main([*argv, "--dry-run"] if dry_run else argv)

    ref, patch, seen_dry = calls[0]
    assert (code, len(calls), seen_dry) == (0, 1, dry_run)
    assert (ref.owner, ref.repo, ref.number) == ("o", "r", 7)
    assert (patch.title, patch.sections, patch.fields, patch.expected_version) == (
        "New",
        {"Outcome": "Done."},
        {"Work type": "Planned"},
        3,
    )
    assert patch.clear_fields == ["Severity"]
    assert json.loads(capsys.readouterr().out)["dry_run"] is dry_run


@pytest.mark.parametrize(
    "argv",
    [
        ["edit", "not-a-ref"],
        ["edit", "o/r#7", "--bogus"],
        ["edit", "o/r#7", "--section", "no-separator"],
    ],
)
def test_issue_edit_usage_errors(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["issue", *argv]) == 64
    assert capsys.readouterr().err.startswith("tbhbdev issue edit: ")


@pytest.mark.parametrize(
    ("error", "expected"), [(Refused("no"), 1), (ValueError("bad"), 2)]
)
def test_issue_edit_failures(
    error: Exception,
    expected: int,
    mocker: pytest_mock.MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mocker.patch("tbhbdev.issue.edit.edit_issue", autospec=True, side_effect=error)
    assert cli.main(["issue", "edit", "o/r#7"]) == expected
    assert capsys.readouterr().err.startswith("tbhbdev issue edit: ")


def _mut(iid: str, *pairs: tuple[str, str]) -> Json:
    f = [{"fieldId": k, "singleSelectOptionId": v} for k, v in pairs]
    return {"issue": iid, "fields": f}


_ORG_FIELD_NODES: list[Json] = [
    {
        "id": fid,
        "name": name,
        "dataType": "SINGLE_SELECT",
        "visibility": "RESTRICTED",
        "options": [{"id": oid, "name": oname} for oid, oname in opts],
    }
    for fid, name, opts in (
        ("F_WORK", "Work type", [("O_PLANNED", "Planned")]),
        (
            "F_WS",
            "Work status",
            [("O_BACKLOG", "Backlog"), ("O_TODO", "Todo"), ("O_PROG", "In progress")],
        ),
        ("F_READY", "Readiness", [("O_DRAFT", "Draft"), ("O_READY", "Ready")]),
    )
]


class _EditClient:
    def __init__(
        self, records: dict[str, Json], field_values: dict[str, str] | None = None
    ) -> None:
        self.patched, self.issues, self.mutations = False, records, []
        self.field_values = field_values or {}

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if method == "GET":
            if path == "/repos/example/demo":
                return {"full_name": "example/demo", "visibility": "private"}
            return copy.deepcopy(self.issues[path])
        assert (method, payload is not None) == ("PATCH", True)
        self.patched, cur = True, self.issues[path]
        cur.update(payload)
        if isinstance(ver := cur.get("version"), int):
            cur["version"] = ver + 1
        return copy.deepcopy(cur)

    def graphql(self, query: str, variables: Json) -> Json:
        if query == of.ORG_FIELDS:
            org = {"issueFields": {"nodes": _ORG_FIELD_NODES}}
            return {"data": {"organization": org}}
        if query == of.ISSUE_FIELD_VALUES:
            n = [
                {"selected": v, "field": {"name": k}}
                for k, v in self.field_values.items()
            ]
            iv = {"issueFieldValues": {"nodes": n}}
            return {"data": {"repository": {"issue": iv}}}
        if query == of.SET_ORG_FIELDS:
            self.mutations.append(variables)
            iid = variables["issue"]
            return {"data": {"setIssueFieldValue": {"issue": {"id": iid}}}}
        return {}


def _defect() -> Json:
    rec = (
        '{"version": 1, "values": {"Severity": "SEV2", '
        '"Priority": "P1", "Estimate": null}}'
    )
    body = (
        "## Outcome\n\nOld.\n\n## Context\n\n```\n## Outcome\n```\n\n"
        f"```json tbhbdev-record\n{rec}\n```\n"
    )
    return {
        "number": 7,
        "node_id": "ISSUE_7",
        "title": "Export fails",
        "type": {"name": "Defect"},
        "labels": [{"name": "area:cli"}],
        "assignees": [{"login": "alice"}],
        "version": 1,
        "body": body,
    }


@pytest.mark.usefixtures("private_issue_scans")
def test_edit_issue_sections_fields_and_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ref, noop = IssueRef("example", "demo", 7), IssueEdit()
    client = _EditClient({ref.path: _defect()})
    assert edit_issue(ref, noop, client=client, dry_run=True)["changed_keys"] == []
    assert edit_issue(ref, noop, client=client)["changed_keys"] == []
    t = IssueEdit(title="Export")
    assert edit_issue(ref, t, client=client)["changed_keys"] == ["title"]
    p1 = IssueEdit(title="Dry", clear_fields=("Severity",))
    dry = edit_issue(ref, p1, client=client, dry_run=True)
    assert (dry["dry_run"], dry["changed_keys"]) == (True, ["body", "title"])
    assert dry["proposed_version"] == 3
    p2 = IssueEdit(
        sections={"Outcome": "New.", "Notes": "Added."},
        clear_fields=("Severity", "Estimate"),
        expected_version=2,
    )
    res = edit_issue(ref, p2, client=client)
    after = client.issues[ref.path]
    body = str(after["body"])
    assert res["changed_keys"] == ["body"]
    assert all(s in body for s in ("## Outcome\n\nNew.", "## Notes\n\nAdded."))
    assert '"Priority": "P1"' in body
    assert not any(s in body for s in ("Severity", "Estimate"))
    req_id, pre_req = str(uuid.uuid4()), copy.deepcopy(after)
    p3 = IssueEdit(
        title="New", labels=("bug",), assignees=(), fields={"Work type": "Planned"}
    )
    with issue_journal.IssueJournal().request(req_id):
        edit_issue(ref, p3, client=client)
    assert (after["title"], after["labels"], after["assignees"]) == ("New", ["bug"], [])
    assert "Work type" not in str(after["body"])
    assert client.mutations == [_mut("ISSUE_7", ("F_WORK", "O_PLANNED"))]
    replay = _EditClient({ref.path: pre_req})
    with issue_journal.IssueJournal().request(req_id):
        assert edit_issue(ref, p3, client=replay)["version"] == 3
    assert (replay.patched, replay.mutations) == (False, [])


@pytest.mark.usefixtures("private_issue_scans")
def test_edit_issue_field_sets_org_field_not_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ref = IssueRef("example", "demo", 9)
    issue = {
        **_defect(),
        "number": 9,
        "node_id": "ISSUE_9",
        "type": {"name": "Feature"},
        "body": "## Outcome\n\nShip it.\n",
    }
    client = _EditClient({ref.path: issue})
    p = IssueEdit(fields={"Work type": "Planned"})
    dry = edit_issue(ref, p, client=client, dry_run=True)
    assert (dry["changed_keys"], dry["payload"]) == (["org_fields"], {})
    plan = cast("list[Json]", cast("Json", dry["org_fields"])["fields"])
    assert (plan[0]["option_id"], client.patched) == ("O_PLANNED", False)
    res = edit_issue(ref, p, client=client, caller="tbhbdev issue edit")
    assert (res["changed_keys"], res["version"]) == (["org_fields"], 2)
    assert (res["org_fields"], client.patched) == ({"Work type": "Planned"}, False)
    assert client.issues[ref.path]["body"] == "## Outcome\n\nShip it.\n"
    assert client.mutations == [_mut("ISSUE_9", ("F_WORK", "O_PLANNED"))]
    assert read_jsonl(tmp_path / "audit.jsonl")[-1]["verb"] == "set_org_fields"
    sec = edit_issue(ref, IssueEdit(sections={"Outcome": "Done."}), client=client)
    assert (sec["changed_keys"], client.patched, sec["version"]) == (["body"], True, 2)
    assert client.issues[ref.path]["body"] == "## Outcome\n\nDone.\n"
    client.patched, bogus = False, IssueEdit(fields={"Work type": "Bogus"})
    for dry_mode in (True, False):
        with pytest.raises(Refused):
            edit_issue(ref, bogus, client=client, dry_run=dry_mode)
    assert (client.patched, len(client.mutations)) == (False, 1)


@pytest.mark.usefixtures("private_issue_scans")
def test_edit_issue_work_status_enforces_entry_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: pytest_mock.MockerFixture
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ok = type("L", (), {"refusals": []})()
    mocker.patch("tbhbdev.content.issue.edit.lint", autospec=True, return_value=ok)
    ref, r, w, v = (
        IssueRef("example", "demo", 7),
        "Readiness",
        "Work status",
        "Verification",
    )
    cases: list[tuple[dict[str, str], dict[str, str | float], str | None, str]] = [
        ({r: "Draft"}, {w: "Todo"}, None, "Readiness must be"),
        ({r: "Draft"}, {r: "Ready", w: "Todo"}, None, "Readiness must be"),
        (
            {r: "Ready", v: "Unverified"},
            {w: "In progress"},
            None,
            "Verification must be",
        ),
        ({r: "Ready"}, {w: "Todo", r: "Draft"}, None, "Readiness must be"),
        ({r: "Ready"}, {w: "Todo"}, "Defect", "Verification must be"),
    ]
    for cur_fields, patch_fields, issue_type, match in cases:
        iss = _defect()
        if issue_type == "Defect":
            iss["type"] = {"name": "Feature"}
        client = _EditClient({ref.path: iss}, cur_fields)
        patch = IssueEdit(issue_type=issue_type, fields=patch_fields)
        for dry_mode in (True, False):
            with pytest.raises(Refused, match=match):
                edit_issue(ref, patch, client=client, dry_run=dry_mode)
            assert client.mutations == []


def test_edit_issue_work_status_allows_ready_and_backlog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ref = IssueRef("example", "demo", 7)
    c1 = _EditClient({ref.path: _defect()}, {"Readiness": "Draft"})
    edit_issue(ref, IssueEdit(fields={"Work status": "Backlog"}), client=c1)
    c2 = _EditClient(
        {ref.path: _defect()}, {"Readiness": "Ready", "Verification": "Verified"}
    )
    edit_issue(ref, IssueEdit(fields={"Work status": "Todo"}), client=c2)
    c3 = _EditClient(
        {ref.path: _defect()}, {"Readiness": "Ready", "Work status": "Todo"}
    )
    res = edit_issue(ref, IssueEdit(fields={"Readiness": "Draft"}), client=c3)
    assert res["org_fields"] == {"Readiness": "Draft", "Work status": "Backlog"}
    assert (len(c1.mutations), len(c2.mutations)) == (1, 1)
    assert c3.mutations == [
        _mut("ISSUE_7", ("F_READY", "O_DRAFT"), ("F_WS", "O_BACKLOG"))
    ]
