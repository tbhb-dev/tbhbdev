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


_WORK_TYPE: Json = {
    "id": "F_WORK",
    "name": "Work type",
    "dataType": "SINGLE_SELECT",
    "visibility": "RESTRICTED",
    "options": [{"id": "O_PLANNED", "name": "Planned"}],
}
_WORK_STATUS: Json = {
    "id": "F_WS",
    "name": "Work status",
    "dataType": "SINGLE_SELECT",
    "visibility": "RESTRICTED",
    "options": [
        {"id": "O_BACKLOG", "name": "Backlog"},
        {"id": "O_TODO", "name": "Todo"},
        {"id": "O_PROG", "name": "In progress"},
    ],
}
_READINESS: Json = {
    "id": "F_READY",
    "name": "Readiness",
    "dataType": "SINGLE_SELECT",
    "visibility": "RESTRICTED",
    "options": [
        {"id": "O_DRAFT", "name": "Draft"},
        {"id": "O_READY", "name": "Ready"},
    ],
}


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
        assert method == "PATCH"
        assert payload is not None
        self.patched, cur = True, self.issues[path]
        cur.update(payload)
        if isinstance(ver := cur.get("version"), int):
            cur["version"] = ver + 1
        return copy.deepcopy(cur)

    def graphql(self, query: str, variables: Json) -> Json:
        if query == of.ORG_FIELDS:
            return {
                "data": {
                    "organization": {
                        "issueFields": {"nodes": [_WORK_TYPE, _WORK_STATUS, _READINESS]}
                    }
                }
            }
        if query == of.ISSUE_FIELD_VALUES:
            nodes = [
                {"selected": val, "field": {"name": name}}
                for name, val in self.field_values.items()
            ]
            return {
                "data": {
                    "repository": {"issue": {"issueFieldValues": {"nodes": nodes}}}
                }
            }
        if query == of.SET_ORG_FIELDS:
            self.mutations.append(variables)
            return {
                "data": {"setIssueFieldValue": {"issue": {"id": variables["issue"]}}}
            }
        return {}


def _defect() -> Json:
    body = (
        "## Outcome\n\nOld.\n\n## Context\n\n```\n## Outcome\n```\n\n"
        '```json tbhbdev-record\n{"version": 1, '
        '"values": {"Severity": "SEV2", "Priority": "P1", "Estimate": null}}\n```\n'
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
    ref = IssueRef("example", "demo", 7)
    path = ref.path
    client = _EditClient({path: _defect()})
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
            clear_fields=("Severity", "Estimate"),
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
    assert "Estimate" not in str(after["body"])
    req_id, pre_req = str(uuid.uuid4()), copy.deepcopy(after)
    patch = IssueEdit(
        title="New", labels=("bug",), assignees=(), fields={"Work type": "Planned"}
    )
    with issue_journal.IssueJournal().request(req_id):
        edit_issue(ref, patch, client=client)
    assert (after["title"], after["labels"], after["assignees"]) == ("New", ["bug"], [])
    assert "Work type" not in str(after["body"])
    assert "Severity" not in str(after["body"])
    assert client.mutations == [
        {
            "issue": "ISSUE_7",
            "fields": [{"fieldId": "F_WORK", "singleSelectOptionId": "O_PLANNED"}],
        }
    ]
    replay_client = _EditClient({path: pre_req})
    with issue_journal.IssueJournal().request(req_id):
        assert edit_issue(ref, patch, client=replay_client)["version"] == 3
    assert not replay_client.patched
    assert replay_client.mutations == []


@pytest.mark.usefixtures("private_issue_scans")
def test_edit_issue_field_sets_org_field_not_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ref = IssueRef("example", "demo", 9)
    path = ref.path
    issue: Json = {
        "number": 9,
        "node_id": "ISSUE_9",
        "title": "Plain feature",
        "type": {"name": "Feature"},
        "labels": [],
        "assignees": [],
        "body": "## Outcome\n\nShip it.\n",
    }
    client = _EditClient({path: issue})

    dry = edit_issue(
        ref, IssueEdit(fields={"Work type": "Planned"}), client=client, dry_run=True
    )
    assert dry["changed_keys"] == ["org_fields"]
    assert dry["payload"] == {}
    assert dry["proposed_version"] == 1
    assert cast("Json", dry["org_fields"])["fields"] == [
        {
            "field": "Work type",
            "field_id": "F_WORK",
            "option_id": "O_PLANNED",
            "audience": "RESTRICTED",
        }
    ]
    assert not client.patched
    assert client.mutations == []

    res = edit_issue(
        ref,
        IssueEdit(fields={"Work type": "Planned"}),
        client=client,
        caller="tbhbdev issue edit",
    )
    assert res["changed_keys"] == ["org_fields"]
    assert res["org_fields"] == {"Work type": "Planned"}
    assert res["version"] == 1
    assert not client.patched
    assert client.issues[path]["body"] == "## Outcome\n\nShip it.\n"
    assert client.mutations == [
        {
            "issue": "ISSUE_9",
            "fields": [{"fieldId": "F_WORK", "singleSelectOptionId": "O_PLANNED"}],
        }
    ]
    entries = read_jsonl(tmp_path / "audit.jsonl")
    assert entries[-1]["verb"] == "set_org_fields"
    assert entries[-1]["caller"] == "tbhbdev issue edit"

    section_res = edit_issue(
        ref, IssueEdit(sections={"Outcome": "Done."}), client=client
    )
    assert section_res["changed_keys"] == ["body"]
    assert client.patched
    assert client.issues[path]["body"] == "## Outcome\n\nDone.\n"
    assert section_res["version"] == 1
    assert len(client.mutations) == 1

    client.patched = False
    for dry_mode in (True, False):
        with pytest.raises(Refused):
            edit_issue(
                ref,
                IssueEdit(fields={"Work type": "Bogus"}),
                client=client,
                dry_run=dry_mode,
            )
    assert not client.patched
    assert len(client.mutations) == 1


@pytest.mark.parametrize("dry_mode", [True, False])
def test_edit_issue_work_status_enforces_entry_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dry_mode: bool
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ref = IssueRef("example", "demo", 7)
    draft_client = _EditClient({ref.path: _defect()}, {"Readiness": "Draft"})
    with pytest.raises(Refused, match="Readiness must be Ready"):
        edit_issue(
            ref,
            IssueEdit(fields={"Work status": "Todo"}),
            client=draft_client,
            dry_run=dry_mode,
        )
    assert draft_client.mutations == []

    unverified = _EditClient(
        {ref.path: _defect()},
        {"Readiness": "Ready", "Verification": "Unverified"},
    )
    with pytest.raises(Refused, match="Verification must be Verified"):
        edit_issue(
            ref,
            IssueEdit(fields={"Work status": "In progress"}),
            client=unverified,
            dry_run=dry_mode,
        )
    assert unverified.mutations == []

    ready_client = _EditClient({ref.path: _defect()}, {"Readiness": "Ready"})
    with pytest.raises(Refused, match="Readiness must be Ready"):
        edit_issue(
            ref,
            IssueEdit(fields={"Work status": "Todo", "Readiness": "Draft"}),
            client=ready_client,
            dry_run=dry_mode,
        )
    assert ready_client.mutations == []


def test_edit_issue_work_status_allows_ready_and_backlog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))
    ref = IssueRef("example", "demo", 7)
    draft_client = _EditClient({ref.path: _defect()}, {"Readiness": "Draft"})
    edit_issue(ref, IssueEdit(fields={"Work status": "Backlog"}), client=draft_client)
    assert len(draft_client.mutations) == 1

    verified_client = _EditClient(
        {ref.path: _defect()},
        {"Readiness": "Ready", "Verification": "Verified"},
    )
    edit_issue(ref, IssueEdit(fields={"Work status": "Todo"}), client=verified_client)
    assert len(verified_client.mutations) == 1
