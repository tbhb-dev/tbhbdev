import copy
import json
import uuid
from types import SimpleNamespace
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
    if dry_run:
        argv += ["--clear-preamble", "--dry-run"]
    code = cli.main(argv)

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
    assert patch.clear_preamble is dry_run
    assert json.loads(capsys.readouterr().out)["dry_run"] is dry_run


@pytest.mark.parametrize(
    "argv",
    [
        ["edit", "not-a-ref"],
        ["edit", "o/r#7", "--bogus"],
        ["edit", "o/r#7", "--section", "no-separator"],
        ["edit", "o/r#7", "--request-id", " "],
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
        if isinstance(new_type := payload.get("type"), str):
            cur["type"] = {"name": new_type}
        if isinstance(ver := cur.get("version"), int):
            cur["version"] = ver + 1
        return copy.deepcopy(cur)

    def graphql(self, query: str, variables: Json) -> Json:
        if query == of.ORG_FIELDS:
            org = {"issueFields": {"nodes": _ORG_FIELD_NODES}}
            return {"data": {"organization": org}}
        if query == of.ISSUE_FIELD_VALUES:
            fv = self.field_values.items()
            n = [{"selected": v, "field": {"name": k}} for k, v in fv]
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


@pytest.mark.parametrize(
    ("preamble", "sections"),
    [
        (
            "Old introduction.\u2028More text.\n\n```md\n## Example\n```\n\n",
            "## Outcome\n\nKeep two spaces.  \n\n## Verification\n\nKeep this too.",
        ),
        ("", "Outcome\r\n-------\r\n\r\nKeep this too.\r\n"),
        ("Old introduction.\n", ""),
    ],
)
@pytest.mark.usefixtures("private_issue_scans")
def test_issue_edit_replaces_preamble_in_dry_run(
    preamble: str,
    sections: str,
    mocker: pytest_mock.MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = IssueRef("example", "demo", 7).path
    body = preamble + sections
    client = _EditClient({path: {**_defect(), "body": body}})
    mocker.patch(
        "tbhbdev.content.issues.resolve_client", autospec=True, return_value=client
    )
    vale = mocker.patch(
        "tbhbdev.content.issue_client.vale_errors", autospec=True, return_value=[]
    )

    code = cli.main(
        [
            "issue",
            "edit",
            "example/demo#7",
            "--section",
            "Preamble=New introduction.",
            "--dry-run",
        ]
    )

    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["changed_keys"] == ["body"]
    expected = f"New introduction.\n\n{sections}" if sections else "New introduction.\n"
    assert result["payload"] == {"body": expected}
    vale.assert_called_once_with(expected)
    assert (client.patched, client.issues[path]["body"]) == (False, body)


@pytest.mark.usefixtures("private_issue_scans")
def test_edit_issue_sections_fields_and_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ref, noop = IssueRef("example", "demo", 7), IssueEdit()
    client = _EditClient({ref.path: _defect()})

    def _e(p: IssueEdit, *, dry: bool = False) -> Json:
        return edit_issue(ref, p, client=client, dry_run=dry)

    assert _e(noop, dry=True)["changed_keys"] == []
    assert _e(noop)["changed_keys"] == []
    assert _e(IssueEdit(title="Export"))["changed_keys"] == ["title"]
    dry = _e(IssueEdit(title="Dry", clear_fields=("Severity",)), dry=True)
    assert (dry["dry_run"], dry["changed_keys"]) == (True, ["body", "title"])
    assert dry["proposed_version"] == 3
    secs, clr = {"Outcome": "New.", "Notes": "Added."}, ("Severity", "Estimate")
    res = _e(IssueEdit(sections=secs, clear_fields=clr, expected_version=2))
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
    assert _e(IssueEdit(labels=()), dry=True)["changed_keys"] == ["labels"]
    replay = _EditClient({ref.path: pre_req})
    with issue_journal.IssueJournal().request(req_id):
        assert edit_issue(ref, p3, client=replay)["version"] == 3
    assert (replay.patched, replay.mutations) == (False, [])


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize("checkpoint_lost", [False, True])
def test_edit_cli_resumes_fields_after_the_title_patch(
    capsys: pytest.CaptureFixture[str],
    mocker: pytest_mock.MockerFixture,
    checkpoint_lost: bool,
) -> None:
    ref = IssueRef("example", "demo", 7)
    client = _EditClient({ref.path: _defect()})
    mocker.patch(
        "tbhbdev.content.issues.resolve_client", autospec=True, return_value=client
    )
    error = TimeoutError("lost reply")
    interrupted = (
        mocker.patch.object(
            issue_journal.IssueJournal, "advance", autospec=True, side_effect=error
        )
        if checkpoint_lost
        else mocker.patch.object(of, "set_org_fields", autospec=True, side_effect=error)
    )
    argv = [
        "issue",
        "edit",
        ref.issue_id,
        "--title",
        "Export again",
        "--if-version",
        "1",
    ]
    argv += ["--request-id", "retry", "--field", "Work type=Planned"]
    assert cli.main(argv) == 2
    assert "request ID retry" in capsys.readouterr().err
    journal = issue_journal.IssueJournal()
    first = journal.receipt("retry")
    assert first is not None
    assert first.completed_steps == (() if checkpoint_lost else ("edit_issue",))
    expected_pending = (
        ("edit_issue", "set_org_fields") if checkpoint_lost else ("set_org_fields",)
    )
    assert first.pending_steps == expected_pending

    mocker.stop(interrupted)
    client.patched = False
    assert cli.main(argv) == 0
    receipt = json.loads(capsys.readouterr().out)["receipt"]
    assert (receipt["status"], receipt["opaque_marker"]) == (
        "completed",
        first.opaque_marker,
    )
    assert receipt["completed_steps"] == ["edit_issue", "set_org_fields"]
    assert not client.patched
    assert len(client.mutations) == 1
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out)["receipt"] == receipt
    assert len(client.mutations) == 1
    assert cli.main([*argv, "--title", "Different"]) == 1
    assert "reused with different input" in capsys.readouterr().err

    argv = [
        "issue",
        "edit",
        ref.issue_id,
        "--title",
        "Export again",
        "--request-id",
        "noop",
    ]
    assert cli.main(argv) == 0
    noop = journal.receipt("noop")
    assert noop is not None
    assert (noop.status, noop.completed_steps) == ("completed", ())
    assert cli.main([*argv[:-1], "blank", "--title", " "]) == 1
    assert journal.receipt("blank") is None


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
def test_edit_issue_rejects_workflow_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ref = IssueRef("example", "demo", 7)
    patches = [
        IssueEdit(fields={"Work status": "Todo"}),
        IssueEdit(fields={"Readiness": "Ready"}),
        IssueEdit(fields={"Verification": "Verified"}),
        IssueEdit(
            sections={"Outcome": "Done."},
            fields={"Work type": "Planned", "Work status": "Todo"},
        ),
        IssueEdit(title="Renamed", fields={"Readiness": "Ready"}),
    ]
    for patch in patches:
        client = _EditClient({ref.path: _defect()}, {"Readiness": "Draft"})
        for dry_mode in (True, False):
            with pytest.raises(Refused, match="cannot set workflow field"):
                edit_issue(ref, patch, client=client, dry_run=dry_mode)
            assert (client.patched, client.mutations) == (False, [])


@pytest.mark.usefixtures("private_issue_scans")
def test_edit_issue_retype_validates_org_fields_against_new_type(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: pytest_mock.MockerFixture,
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    mocker.patch(
        "tbhbdev.content.issue.edit.lint",
        autospec=True,
        return_value=SimpleNamespace(refusals=()),
    )
    ref = IssueRef("example", "demo", 7)
    incident = {**_defect(), "type": {"name": "Incident"}}
    client = _EditClient({ref.path: copy.deepcopy(incident)})
    to_defect = IssueEdit(issue_type="Defect", fields={"Work type": "Planned"})
    dry = edit_issue(ref, to_defect, client=client, dry_run=True)
    assert (dry["changed_keys"], client.patched) == (["org_fields", "type"], False)
    res = edit_issue(ref, to_defect, client=client)
    assert (res["changed_keys"], client.patched) == (["org_fields", "type"], True)
    assert client.issues[ref.path]["type"] == {"name": "Defect"}
    assert client.mutations == [_mut("ISSUE_7", ("F_WORK", "O_PLANNED"))]

    defect_client = _EditClient({ref.path: _defect()})
    to_incident = IssueEdit(issue_type="Incident", fields={"Work type": "Planned"})
    for dry_mode in (True, False):
        with pytest.raises(Refused, match="Incident"):
            edit_issue(ref, to_incident, client=defect_client, dry_run=dry_mode)
        assert (defect_client.patched, defect_client.mutations) == (False, [])
