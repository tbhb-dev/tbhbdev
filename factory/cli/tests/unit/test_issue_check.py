import json
import subprocess  # nosec B404
from typing import TYPE_CHECKING

import pytest

from tbhbdev import issue_check

if TYPE_CHECKING:
    from pathlib import Path

type IssueMap = dict[str, dict[str, object]]
type Fixture = tuple[str, str, str, IssueMap]


def _fake_client(
    monkeypatch: pytest.MonkeyPatch,
    responses: IssueMap | Exception,
) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    class Client:
        def rest(self, method: str, path: str) -> dict[str, object]:
            calls.append((method, path))
            if isinstance(responses, Exception):
                raise responses
            if path not in responses:
                raise subprocess.CalledProcessError(1, ["gh", "api", path])
            return responses[path]

    monkeypatch.setattr("tbhbdev.issue_check.GhClient", Client)
    return calls


_VALID_FIXTURES: list[Fixture] = [
    (
        "chore",
        "Remove unused template helper",
        (
            "## Outcome\n\n"
            "The unused helper is removed from the repository.\n\n"
            "## Verification\n\n"
            "- V1: Helper file is absent.\n"
        ),
        {},
    ),
    (
        "defect",
        "Preview freezes when opened",
        (
            "## Outcome\n\n"
            "Readers can reopen previews.\n\n"
            "## Actual\n\n"
            "The preview freezes.\n\n"
            "## Reproduction\n\n"
            "1. Open report.\n\n"
            "## Acceptance criteria\n\n"
            "- AC1: Preview responds.\n\n"
            "## Verification\n\n"
            "- V1: Regression test: Preview responds.\n"
        ),
        {},
    ),
    (
        "epic",
        "Weekly report delivery",
        (
            "## Outcome\n\n"
            "Weekly reports arrive on Monday.\n\n"
            "## Context\n\n"
            "Teams need scheduled reports.\n\n"
            "## Acceptance criteria\n\n"
            "- AC1: Weekly reports arrive.\n\n"
            "## Verification\n\n"
            "- V1: Monday run succeeds.\n"
        ),
        {
            "/repos/o/r/issues/10": {
                "title": "Reports reach every team",
                "type": {"name": "Initiative"},
            }
        },
    ),
    (
        "feature",
        "Readers can retry previews",
        (
            "## Outcome\n\n"
            "Readers can reopen previews.\n\n"
            "## Context\n\n"
            "Readers need reliable previews.\n\n"
            "## Acceptance criteria\n\n"
            "- AC1: Preview responds.\n"
            "- AC2: Retry works.\n\n"
            "## Verification\n\n"
            "- V1: Preview responds.\n"
        ),
        {
            "/repos/o/r/issues/10": {
                "title": "Weekly report delivery",
                "type": {"name": "Epic"},
            }
        },
    ),
    (
        "imported",
        "Original imported title",
        "## Context\n\nOriginal imported issue text.\n",
        {},
    ),
    (
        "incident",
        "Reports vanished during export",
        (
            "## Context\n\n"
            "Exports stopped after the deploy.\n\n"
            "## Next step\n\n"
            "Restore the export queue.\n"
        ),
        {},
    ),
    (
        "initiative",
        "Reports reach every team",
        (
            "## Outcome\n\n"
            "Every team receives weekly reports.\n\n"
            "## Context\n\n"
            "Manual exports are slow.\n\n"
            "## Acceptance criteria\n\n"
            "- AC1: Teams receive reports.\n\n"
            "## Verification\n\n"
            "- V1: Delivery log shows all teams.\n"
        ),
        {},
    ),
    (
        "research",
        "Which cache improves reports?",
        (
            "## Question\n\n"
            "Which cache wins?\n\n"
            "## Decision\n\n"
            "Choose cache policy.\n\n"
            "## Scope\n\n"
            "Compare cache results.\n\n"
            "## Deliverable location\n\n"
            "reports/cache.md\n\n"
            "## Verification\n\n"
            "- V1: The report exists at the stated deliverable location\n"
        ),
        {},
    ),
    (
        "spike",
        "Which cache improves reports?",
        (
            "## Question\n\n"
            "Which cache wins?\n\n"
            "## Decision\n\n"
            "Choose cache policy.\n\n"
            "## Acceptance criteria\n\n"
            "- AC1: Preview responds.\n\n"
            "## Verification\n\n"
            "- V1: Preview responds.\n"
        ),
        {},
    ),
    (
        "task",
        "Add a report preview retry button",
        (
            "## Description\n\n"
            "Add a retry button to the report preview so readers can recover "
            "from a temporary loading error.\n\n"
            "## Verification\n\n"
            "- V1: The preview loads when readers retry.\n"
        ),
        {},
    ),
]


@pytest.mark.parametrize(
    "fixture",
    _VALID_FIXTURES,
    ids=[row[0] for row in _VALID_FIXTURES],
)
def test_check_valid_issue_per_type(
    fixture: Fixture,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    kind, title, body, extra_issues = fixture
    issue_payload: dict[str, object] = {
        "title": title,
        "body": body,
        "type": {"name": kind.capitalize()},
        "labels": [{"name": "area:factory"}],
    }
    if extra_issues:
        issue_payload["parent_issue_url"] = "https://api.github.com/repos/o/r/issues/10"
    responses: IssueMap = {"/repos/o/r/issues/1": issue_payload, **extra_issues}
    _fake_client(monkeypatch, responses)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    code = issue_check.run("o/r#1", json_output=True)
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["schema_version"] == 1
    assert result["outcome"] == "pass"
    assert [f for f in result["findings"] if f["severity"] == "error"] == []


@pytest.mark.parametrize(
    "fixture",
    _VALID_FIXTURES,
    ids=[row[0] for row in _VALID_FIXTURES],
)
def test_check_invalid_issue_per_type(
    fixture: Fixture,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    kind, title, _, extra_issues = fixture
    issue_payload: dict[str, object] = {
        "title": title,
        "body": "Missing required sections.",
        "type": {"name": kind.capitalize()},
        "labels": [{"name": "area:factory"}],
    }
    if extra_issues:
        issue_payload["parent_issue_url"] = "https://api.github.com/repos/o/r/issues/10"
    responses: IssueMap = {"/repos/o/r/issues/1": issue_payload, **extra_issues}
    _fake_client(monkeypatch, responses)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    code = issue_check.run("o/r#1", json_output=True)
    assert code == 1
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
    _fake_client(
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

    code = issue_check.run("o/r#1", json_output=True)
    assert code == 1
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
    ids=[
        "feature-no-parent",
        "feature-wrong-parent",
        "epic-no-parent",
        "epic-wrong-parent",
    ],
)
def test_check_requires_right_parent_type(
    kind: str,
    parent_url: str | None,
    parent_type: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fixture = next(row for row in _VALID_FIXTURES if row[0] == kind)
    _, title, body, _ = fixture
    issue_payload: dict[str, object] = {
        "title": title,
        "body": body,
        "type": {"name": kind.capitalize()},
        "labels": [{"name": "area:factory"}],
        "parent_issue_url": parent_url,
    }
    responses: IssueMap = {"/repos/o/r/issues/1": issue_payload}
    if parent_url is not None and parent_type is not None:
        responses["/repos/o/r/issues/10"] = {
            "title": "Parent issue",
            "type": {"name": parent_type},
        }
    _fake_client(monkeypatch, responses)

    code = issue_check.run("o/r#1", json_output=True)
    assert code == 1
    result = json.loads(capsys.readouterr().out)
    assert result["outcome"] == "fail"
    assert any(
        f["rule"] == "parent-type" and f["section"] == "parent"
        for f in result["findings"]
    )


def test_check_api_failure_returns_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _fake_client(monkeypatch, subprocess.CalledProcessError(1, ["gh", "api"]))

    code = issue_check.run("o/r#1", json_output=True)
    assert code == 2
    out = capsys.readouterr().out
    assert "pass" not in out
    result = json.loads(out)
    assert result["schema_version"] == 1
    assert result["outcome"] == "error"
    assert any(
        f["rule"] == "api-error" and f["section"] == "api" for f in result["findings"]
    )


def test_check_parent_api_failure_returns_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, title, body, _ = next(row for row in _VALID_FIXTURES if row[0] == "feature")
    _fake_client(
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

    code = issue_check.run("o/r#1", json_output=True)
    assert code == 2
    out = capsys.readouterr().out
    assert "pass" not in out
    result = json.loads(out)
    assert result["outcome"] == "error"
    assert any(
        f["rule"] == "api-error" and f["section"] == "api" for f in result["findings"]
    )
