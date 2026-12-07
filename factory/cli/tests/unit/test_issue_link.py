# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for issue link duplicate support and legacy direction replay."""

import json
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from tbhbdev.content import issues as content
from tbhbdev.pull_request import close, repository

if TYPE_CHECKING:
    from pathlib import Path


def test_issue_link_duplicate_and_remove(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    def rest(method: str, path: str, _payload: object = None) -> dict[str, object]:
        assert method == "GET"
        number = int(path.rsplit("/", 1)[1])
        return {"id": 100 + number, "node_id": f"I_{number}", "updated_at": "v1"}

    def graphql(query: str, variables: dict[str, object]) -> dict[str, object]:
        sent = dict(variables["input"])  # type: ignore[arg-type]
        if "closeIssue(" in query:
            calls.append(("closeIssue", sent))
            return {"data": {"closeIssue": {"issue": {"state": "CLOSED"}}}}
        if "unmarkIssueAsDuplicate(" in query:
            calls.append(("unmarkIssueAsDuplicate", sent))
            return {
                "data": {"unmarkIssueAsDuplicate": {"duplicate": {"state": "CLOSED"}}}
            }
        calls.append(("reopenIssue", sent))
        return {"data": {"reopenIssue": {"issue": {"state": "OPEN"}}}}

    client = Mock(
        spec=content.Client,
        rest=Mock(side_effect=rest),
        graphql=Mock(side_effect=graphql),
    )
    monkeypatch.setattr(repository, "origin_repository", lambda: "tbhb-dev/tbhbdev")
    monkeypatch.setattr(content, "GitHubClient", lambda: client)
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))

    assert close.main(["issue", "link", "#7", "--duplicate", "#9", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "kind": "duplicate",
        "issue": "tbhb-dev/tbhbdev#7",
        "target": "tbhb-dev/tbhbdev#9",
        "forward": "duplicate_of",
        "reverse": "duplicates",
    }
    assert calls == []

    assert close.main(["issue", "link", "#7", "--duplicate", "#9"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "kind": "duplicate",
        "issue": "tbhb-dev/tbhbdev#7",
        "target": "tbhb-dev/tbhbdev#9",
        "forward": "duplicate_of",
        "reverse": "duplicates",
    }
    assert calls == [
        (
            "closeIssue",
            {"issueId": "I_7", "stateReason": "DUPLICATE", "duplicateIssueId": "I_9"},
        )
    ]
    calls.clear()

    assert close.main(["issue", "link", "#7", "--duplicate", "#9", "--remove"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "kind": "duplicate",
        "issue": "tbhb-dev/tbhbdev#7",
        "target": "tbhb-dev/tbhbdev#9",
        "forward": "duplicate_of",
        "reverse": "duplicates",
    }
    assert calls == [
        ("unmarkIssueAsDuplicate", {"duplicateId": "I_7", "canonicalId": "I_9"}),
        ("reopenIssue", {"issueId": "I_7"}),
    ]

    assert close.main(["issue", "link", "#7", "--duplicate", "#7"]) == 1
    assert "cannot be its own duplicate" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("verb", "directions"),
    [
        ("block", (["#7", "--by", "#9"], ["#9", "--blocking", "#7"])),
        ("unblock", (["#7", "--by", "#9"], ["#9", "--blocking", "#7"])),
    ],
)
def test_v2_replay_legacy_direction_flags_compares_edges(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    verb: str,
    directions: tuple[list[str], list[str]],
) -> None:
    first_flags, second_flags = directions
    writes: list[tuple[str, str, object]] = []

    def rest(method: str, path: str, payload: object = None) -> object:
        if method != "GET":
            writes.append((method, path, payload))
            empty: dict[str, object] = {}
            return empty
        if path == "/repos/tbhb-dev/tbhbdev":
            return {"full_name": "tbhb-dev/tbhbdev", "visibility": "public"}
        if path.endswith("/dependencies/blocked_by?per_page=100"):
            no_blockers: list[object] = []
            return no_blockers
        number = int(path.rsplit("/", 1)[1])
        return {"id": 1000 + number, "url": path, "type": {"name": "Task"}}

    client = Mock(spec=content.Client, rest=Mock(side_effect=rest))
    monkeypatch.setattr(repository, "origin_repository", lambda: "tbhb-dev/tbhbdev")
    monkeypatch.setattr(content, "GitHubClient", lambda: client)
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))

    parser = close.build_parser("tbhbdev")
    edges = []
    for argv in (["issue", verb, *first_flags], ["issue", verb, *second_flags]):
        assert close.main(argv) == 0
        assert capsys.readouterr().out == ""
        _, first, second = close.relationship_edge(parser.parse_args(argv))
        issue = close.issue_ref(first, "tbhb-dev/tbhbdev")
        target = close.issue_ref(second, "tbhb-dev/tbhbdev")
        edge = (
            content.set_edge(client, content.Kind.BLOCKER, issue, target)
            if verb == "block"
            else content.remove_edge(client, content.Kind.BLOCKER, issue, target)
        )
        edges.append(edge)
    assert (
        edges[0]
        == edges[1]
        == content.Edge(
            content.Kind.BLOCKER,
            content.IssueRef("tbhb-dev", "tbhbdev", 7),
            content.IssueRef("tbhb-dev", "tbhbdev", 9),
            "blocked_by",
            "blocks",
        )
    )
    assert writes[0] == writes[1]
