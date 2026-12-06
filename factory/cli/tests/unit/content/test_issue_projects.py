# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for adding issues to projects and setting project fields."""

import subprocess
from unittest.mock import ANY, Mock, call
lazy from pathlib import Path

import pytest
import unit.content.test_issues as issue_support
from unit.content.test_issues import REF, RecordingClient, audit, create_demo

from tbhbdev.content import issues as cw

scans = issue_support.scans
pytestmark = pytest.mark.usefixtures("scans")


def test_project(tmp_path: Path) -> None:
    client = RecordingClient()
    value: cw.Json = {"singleSelectOptionId": "OPTION"}
    create_demo(project="PROJECT", fields={"FIELD": value}, client=client)
    variables = {"project": "PROJECT", "item": "ITEM", "field": "FIELD", "value": value}
    assert client.calls[1:] == [
        ("GET", REF.path, None),
        ("graphql", cw.ADD_ITEM, {"project": "PROJECT", "content": "ISSUE"}),
        ("graphql", cw.SET_FIELD, variables),
    ]
    assert [e["verb"] for e in audit(tmp_path)] == [
        "create_issue",
        "add_to_project",
        "set_project_field",
    ]
    cw.add_to_project(REF, "PROJECT", client=client)
    assert len(client.calls) == 6


_UNPROCESSABLE = '{"errors":[{"type":"UNPROCESSABLE"}]}'


def test_project_adopts_existing_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = RecordingClient()
    visibility = {"data": {"node": {"id": "PROJECT", "public": True}}}
    error = subprocess.CalledProcessError(1, "gh", output=_UNPROCESSABLE)
    first_page = {
        "nodes": [None, {"id": "OTHER_ITEM", "project": {"id": "OTHER"}}],
        "pageInfo": {"hasNextPage": True, "endCursor": "next"},
    }
    last_page = {
        "nodes": [{"id": "EXISTING", "project": {"id": "PROJECT"}}],
        "pageInfo": {"hasNextPage": False, "endCursor": None},
    }
    graphql = Mock(
        side_effect=[
            visibility,
            error,
            {"data": {"node": {"projectItems": first_page}}},
            {"data": {"node": {"projectItems": last_page}}},
            {},
        ]
    )
    monkeypatch.setattr(client, "graphql", graphql)
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    value: cw.Json = {"singleSelectOptionId": "OPTION"}
    with journal.request("adopt"):
        cw.add_to_project(REF, "PROJECT", {"FIELD": value}, client=client)
        cw.add_to_project(REF, "PROJECT", {"FIELD": value}, client=client)

    assert graphql.call_args_list == [
        call(ANY, {"project": "PROJECT"}),
        call(cw.ADD_ITEM, {"project": "PROJECT", "content": "ISSUE"}),
        call(ANY, {"content": "ISSUE", "cursor": None}),
        call(ANY, {"content": "ISSUE", "cursor": "next"}),
        call(
            cw.SET_FIELD,
            {
                "project": "PROJECT",
                "item": "EXISTING",
                "field": "FIELD",
                "value": value,
            },
        ),
    ]
    receipt = journal.receipt("adopt")
    assert receipt is not None
    assert receipt.data["project_item_id"] == "EXISTING"


@pytest.mark.parametrize(
    ("stdout", "lookup"),
    [
        (None, False),
        ("invalid JSON", False),
        ("[]", False),
        ('{"errors":[{"type":"FORBIDDEN"}]}', False),
        (_UNPROCESSABLE, True),
    ],
)
def test_project_preserves_add_error_without_matching_item(
    stdout: str | None, lookup: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = RecordingClient()
    error = subprocess.CalledProcessError(1, "gh", output=stdout)
    graphql = Mock(side_effect=[error, {"data": {"node": None}}])
    monkeypatch.setattr(client, "graphql", graphql)

    with pytest.raises(subprocess.CalledProcessError) as caught:
        cw.add_to_project(REF, "PROJECT", client=client)

    assert caught.value is error
    assert graphql.call_count == (2 if lookup else 1)
