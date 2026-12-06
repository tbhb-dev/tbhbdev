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
    monkeypatch: pytest.MonkeyPatch, responses: IssueMap | Exception
) -> None:
    class Client:
        def rest(self, method: str, path: str) -> dict[str, object]:
            assert method == "GET"
            if isinstance(responses, Exception):
                raise responses
            if path not in responses:
                raise subprocess.CalledProcessError(1, ["gh", "api", path])
            return responses[path]

    monkeypatch.setattr("tbhbdev.issue_check.GhClient", Client)


def _sec(*parts: tuple[str, str]) -> str:
    return "\n\n".join(f"## {h}\n\n{b}" for h, b in parts)


_EPIC_PARENT: IssueMap = {
    "/repos/o/r/issues/10": {"title": "Parent", "type": {"name": "Initiative"}}
}
_FEAT_PARENT: IssueMap = {
    "/repos/o/r/issues/10": {"title": "Parent", "type": {"name": "Epic"}}
}

_VALID_FIXTURES: list[Fixture] = [
    (
        "chore",
        "Remove unused template helper",
        _sec(
            ("Outcome", "The unused helper is removed from the repository."),
            ("Verification", "- V1: Helper file is absent."),
        ),
        {},
    ),
    (
        "defect",
        "Preview freezes when opened",
        _sec(
            ("Outcome", "Readers can reopen previews."),
            ("Actual", "The preview freezes."),
            ("Reproduction", "1. Open report."),
            ("Acceptance criteria", "- AC1: Preview responds."),
            ("Verification", "- V1: Regression test: Preview responds."),
        ),
        {},
    ),
    (
        "epic",
        "Weekly report delivery",
        _sec(
            ("Outcome", "Weekly reports arrive on Monday."),
            ("Context", "Teams need scheduled reports."),
            ("Acceptance criteria", "- AC1: Weekly reports arrive."),
            ("Verification", "- V1: Monday run succeeds."),
        ),
        _EPIC_PARENT,
    ),
    (
        "feature",
        "Readers can retry previews",
        _sec(
            ("Outcome", "Readers can reopen previews."),
            ("Context", "Readers need reliable previews."),
            ("Acceptance criteria", "- AC1: Preview responds.\n- AC2: Retry works."),
            ("Verification", "- V1: Preview responds."),
        ),
        _FEAT_PARENT,
    ),
    ("imported", "Original imported title", _sec(("Context", "Original text.")), {}),
    (
        "incident",
        "Reports vanished during export",
        _sec(
            ("Context", "Exports stopped after the deploy."),
            ("Next step", "Restore the export queue."),
        ),
        {},
    ),
    (
        "initiative",
        "Reports reach every team",
        _sec(
            ("Outcome", "Every team receives weekly reports."),
            ("Context", "Manual exports are slow."),
            ("Acceptance criteria", "- AC1: Teams receive reports."),
            ("Verification", "- V1: Delivery log shows all teams."),
        ),
        {},
    ),
    (
        "research",
        "Which cache improves reports?",
        _sec(
            ("Question", "Which cache wins?"),
            ("Decision", "Choose cache policy."),
            ("Scope", "Compare cache results."),
            ("Deliverable location", "reports/cache.md"),
            (
                "Verification",
                "- V1: The report exists at the stated deliverable location",
            ),
        ),
        {},
    ),
    (
        "spike",
        "Which cache improves reports?",
        _sec(
            ("Question", "Which cache wins?"),
            ("Decision", "Choose cache policy."),
            ("Acceptance criteria", "- AC1: Preview responds."),
            ("Verification", "- V1: Preview responds."),
        ),
        {},
    ),
    (
        "task",
        "Add a report preview retry button",
        _sec(
            ("Description", "Add a retry button so readers recover from errors."),
            ("Verification", "- V1: The preview loads when readers retry."),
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
    _fake_client(monkeypatch, _payload(kind, title, body, extra))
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
    _fake_client(monkeypatch, _payload(kind, title, "Missing sections.", extra))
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
    if parent_url is not None and parent_type is not None:
        responses["/repos/o/r/issues/10"] = {
            "title": "Parent",
            "type": {"name": parent_type},
        }
    _fake_client(monkeypatch, responses)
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
    _fake_client(monkeypatch, subprocess.CalledProcessError(1, ["gh", "api"]))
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
    assert issue_check.run("o/r#1", json_output=True) == 2
    out = capsys.readouterr().out
    assert "pass" not in out
    result = json.loads(out)
    assert result["outcome"] == "error"
    assert any(
        f["rule"] == "api-error" and f["section"] == "api" for f in result["findings"]
    )
