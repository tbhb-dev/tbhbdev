"""Live issue inventory reads."""

import argparse
import json
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from tbhbdev.content.issue import read

if TYPE_CHECKING:
    import pytest
    from pytest_mock import MockerFixture

_ID = "12345678-1234-4234-8234-123456789abc"


def test_fresh_list_assigns_missing_org_id(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    fixture = Path(__file__).with_name("testdata") / "read.json"
    cases = json.loads(fixture.read_text(encoding="utf-8"))
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    new_id = mocker.patch(
        "tbhbdev.content.issue.issue_id.uuid4", return_value=UUID(_ID)
    )
    mocker.patch.object(
        read.GitHubClient, "_write_env", return_value={"GH_TOKEN": "stub"}
    )
    args = argparse.Namespace(
        verb="list",
        repo=["octo/demo"],
        fresh=True,
        snapshot=False,
        offline=False,
        include=["fields"],
        json=True,
        cursor=0,
        limit=None,
        **dict.fromkeys(
            ("state", "type", "status", "priority", "label", "run", "pr", "query")
        ),
    )
    for name, body, responses, code, revision in cases["cases"]:
        issue = cases["issue"] | {"body": body}
        page = issue["labels"] | {"nodes": [issue], "totalCount": 1}
        initial = {"data": {"repository": {"page": page}}}
        new_id.reset_mock()
        github = mocker.patch.object(
            read.GitHubClient,
            "_run",
            side_effect=[initial, *(cases["replies"][r] for r in responses)],
        )
        assert read.run_if_requested(args) == code, name
        output = json.loads(capsys.readouterr().out)
        assert output["complete"] is (code == 0), name
        payloads = [call.args[2] for call in github.call_args_list]
        assert len(payloads) == 1 + len(responses), name
        query = payloads[0]["query"]
        assert "issueFieldValues(first:" in query
        assert "labels(first:" in query
        if name == "creation marker":
            new_id.assert_not_called()
        [row] = output["issues"]
        if revision:
            assert row["id"] == row["fields"]["ID"] == _ID, name
            assert row["revisions"]["updated_at"] == revision, name
        else:
            assert row["id"] is None, name
        if "IssueFieldCreateOrUpdateInput" in payloads[-1]["query"]:
            assert payloads[-1]["variables"] == {
                "issue": "issue-node",
                "fields": [{"fieldId": "field-id", "textValue": _ID}],
            }, name
