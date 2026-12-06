import json
import subprocess  # nosec B404
from typing import TYPE_CHECKING

import pytest

from tbhbdev import issue_check

if TYPE_CHECKING:
    from pathlib import Path

type IssueMap = dict[str, dict[str, object]]
type Fixture = tuple[str, str, str, IssueMap]


def _fake(monkeypatch: pytest.MonkeyPatch, responses: IssueMap | Exception) -> None:
    class Client:
        def rest(self, method: str, path: str) -> dict[str, object]:
            assert method == "GET"
            if isinstance(responses, Exception):
                raise responses
            if path not in responses:
                raise subprocess.CalledProcessError(1, ["gh", "api", path])
            return responses[path]

    monkeypatch.setattr("tbhbdev.issue_check.GhClient", Client)


_EPIC: IssueMap = {
    "/repos/o/r/issues/10": {"title": "Parent", "type": {"name": "Initiative"}}
}
_FEAT: IssueMap = {
    "/repos/o/r/issues/10": {"title": "Parent", "type": {"name": "Epic"}}
}

_VALID_FIXTURES: list[Fixture] = [
    (
        "chore",
        "Remove unused template helper",
        (
            "## Outcome\n\nThe unused helper is removed from the repo.\n\n"
            "## Verification\n\n- V1: Helper file is absent."
        ),
        {},
    ),
    (
        "defect",
        "Preview freezes when opened",
        (
            "## Outcome\n\nReaders can reopen previews.\n\n## Actual\n\n"
            "The preview freezes.\n\n## Reproduction\n\n1. Open report.\n\n"
            "## Acceptance criteria\n\n- AC1: Preview responds.\n\n"
            "## Verification\n\n- V1: Regression test: Preview responds."
        ),
        {},
    ),
    (
        "epic",
        "Weekly report delivery",
        (
            "## Outcome\n\nWeekly reports arrive on Monday.\n\n## Context\n\n"
            "Teams need scheduled reports.\n\n## Acceptance criteria\n\n"
            "- AC1: Weekly reports arrive.\n\n## Verification\n\n- V1: Run succeeds."
        ),
        _EPIC,
    ),
    (
        "feature",
        "Readers can retry previews",
        (
            "## Outcome\n\nReaders can reopen previews.\n\n## Context\n\n"
            "Readers need reliable previews.\n\n## Acceptance criteria\n\n"
            "- AC1: Preview responds.\n- AC2: Retry works.\n\n"
            "## Verification\n\n- V1: Preview responds."
        ),
        _FEAT,
    ),
    ("imported", "Original imported title", "## Context\n\nOriginal text.", {}),
    (
        "incident",
        "Reports vanished during export",
        (
            "## Context\n\nExports stopped after deploy.\n\n"
            "## Next step\n\nRestore the export queue."
        ),
        {},
    ),
    (
        "initiative",
        "Reports reach every team",
        (
            "## Outcome\n\nEvery team receives weekly reports.\n\n## Context\n\n"
            "Manual exports are slow.\n\n## Acceptance criteria\n\n"
            "- AC1: Teams receive reports.\n\n## Verification\n\n- V1: Log shows teams."
        ),
        {},
    ),
    (
        "research",
        "Which cache improves reports?",
        (
            "## Question\n\nWhich cache wins?\n\n## Decision\n\nPick a cache.\n\n"
            "## Scope\n\nCompare cache results.\n\n## Deliverable location\n\n"
            "reports/cache.md\n\n## Verification\n\n"
            "- V1: The report exists at the stated deliverable location"
        ),
        {},
    ),
    (
        "spike",
        "Which cache improves reports?",
        (
            "## Question\n\nWhich cache wins?\n\n## Decision\n\nPick a cache.\n\n"
            "## Acceptance criteria\n\n- AC1: Preview responds.\n\n"
            "## Verification\n\n- V1: Preview responds."
        ),
        {},
    ),
    (
        "task",
        "Add a report preview retry button",
        (
            "## Description\n\nAdd a retry button so readers recover from errors.\n\n"
            "## Verification\n\n- V1: The preview loads when readers retry."
        ),
        {},
    ),
]


def _payload(kind: str, title: str, body: str, extra: IssueMap) -> IssueMap:
    issue: dict[str, object] = {
        "title": title,
        "body": body,
        "type": {"name": kind.capitalize()},
        "labels": [{"name": "area:factory"}],
    }
    if extra:
        issue["parent_issue_url"] = "https://api.github.com/repos/o/r/issues/10"
    return {"/repos/o/r/issues/1": issue, **extra}


@pytest.mark.parametrize(
    "fixture", _VALID_FIXTURES, ids=[row[0] for row in _VALID_FIXTURES]
)
def test_check_valid_issue_per_type(
    fixture: Fixture,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    kind, title, body, extra = fixture
    _fake(monkeypatch, _payload(kind, title, body, extra))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert issue_check.run("o/r#1", json_output=True) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["schema_version"] == 1
    assert result["outcome"] == "pass"
    assert [f for f in result["findings"] if f["severity"] == "error"] == []


@pytest.mark.parametrize(
    "fixture", _VALID_FIXTURES, ids=[row[0] for row in _VALID_FIXTURES]
)
def test_check_invalid_issue_per_type(
    fixture: Fixture,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    kind, title, _, extra = fixture
    _fake(monkeypatch, _payload(kind, title, "Missing sections.", extra))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert issue_check.run("o/r#1", json_output=True) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["schema_version"] == 1
    assert result["outcome"] == "fail"
    assert any(
        f["rule"] == "cue" and f["severity"] == "error" for f in result["findings"]
    )


@pytest.mark.parametrize(
    "labels",
    [
        [],
        [{"name": "role:builder"}],
        [{"name": "area:factory"}, {"name": "area:cli"}],
        [{"name": "area:Invalid"}],
    ],
    ids=["missing", "no-area", "multiple", "invalid-format"],
)
def test_check_requires_one_valid_area_label(
    labels: list[dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, title, body, _ = _VALID_FIXTURES[0]
    _fake(
        monkeypatch,
        {
            "/repos/o/r/issues/1": {
                "title": title,
                "body": body,
                "type": {"name": "Chore"},
                "labels": labels,
            }
        },
    )
    assert issue_check.run("o/r#1", json_output=True) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["outcome"] == "fail"
    assert any(
        f["rule"] == "area-label" and f["section"] == "labels"
        for f in result["findings"]
    )


@pytest.mark.parametrize(
    ("kind", "parent_url", "parent_type"),
    [
        ("feature", None, None),
        ("feature", "https://api.github.com/repos/o/r/issues/10", "Initiative"),
        ("epic", None, None),
        ("epic", "https://api.github.com/repos/o/r/issues/10", "Feature"),
    ],
    ids=["feat-none", "feat-wrong", "epic-none", "epic-wrong"],
)
def test_check_requires_right_parent_type(
    kind: str,
    parent_url: str | None,
    parent_type: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, title, body, _ = next(row for row in _VALID_FIXTURES if row[0] == kind)
    responses: IssueMap = {
        "/repos/o/r/issues/1": {
            "title": title,
            "body": body,
            "type": {"name": kind.capitalize()},
            "labels": [{"name": "area:factory"}],
            "parent_issue_url": parent_url,
        }
    }
    if parent_url and parent_type:
        responses["/repos/o/r/issues/10"] = {"type": {"name": parent_type}}
    _fake(monkeypatch, responses)
    assert issue_check.run("o/r#1", json_output=True) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["outcome"] == "fail"
    assert any(
        f["rule"] == "parent-type" and f["section"] == "parent"
        for f in result["findings"]
    )


def test_check_api_failure_returns_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake(monkeypatch, subprocess.CalledProcessError(1, ["gh", "api"]))
    assert issue_check.run("o/r#1", json_output=True) == 2
    out = capsys.readouterr().out
    assert "pass" not in out
    result = json.loads(out)
    assert result["schema_version"] == 1
    assert result["outcome"] == "error"
    assert any(
        f["rule"] == "api-error" and f["section"] == "api" for f in result["findings"]
    )


def test_check_parent_api_failure_returns_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, title, body, _ = next(row for row in _VALID_FIXTURES if row[0] == "feature")
    _fake(
        monkeypatch,
        {
            "/repos/o/r/issues/1": {
                "title": title,
                "body": body,
                "type": {"name": "Feature"},
                "labels": [{"name": "area:factory"}],
                "parent_issue_url": "https://api.github.com/repos/o/r/issues/99",
            }
        },
    )
    assert issue_check.run("o/r#1", json_output=True) == 2
    out = capsys.readouterr().out
    assert "pass" not in out
    result = json.loads(out)
    assert result["outcome"] == "error"
    assert any(
        f["rule"] == "api-error" and f["section"] == "api" for f in result["findings"]
    )
