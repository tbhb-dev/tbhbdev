import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli

if TYPE_CHECKING:
    from tbhbdev.content.issue_edit import IssueEdit
    from tbhbdev.content.issues import IssueRef


@pytest.mark.parametrize("dry_run", [False, True])
def test_issue_edit_calls_edit_issue(
    dry_run: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[tuple[IssueRef, IssueEdit, bool]] = []

    def fake(ref: IssueRef, patch: IssueEdit, **kwargs: object) -> dict[str, object]:
        calls.append((ref, patch, bool(kwargs["dry_run"])))
        return {"dry_run": kwargs["dry_run"], "issue": ref.issue_id}

    monkeypatch.setattr("tbhbdev.issue_edit.edit_issue", fake)
    argv = ["issue", "edit", "o/r#7", "--title", "New", "--section", "Outcome=Done."]
    argv += ["--clear-field", "Severity", "--if-version", "3"]
    code = cli.main([*argv, "--dry-run"] if dry_run else argv)

    ref, patch, seen_dry = calls[0]
    assert (code, len(calls), seen_dry) == (0, 1, dry_run)
    assert (ref.owner, ref.repo, ref.number) == ("o", "r", 7)
    assert (patch.title, patch.sections, patch.expected_version) == (
        "New",
        {"Outcome": "Done."},
        3,
    )
    assert patch.clear_fields == ["Severity"]
    assert json.loads(capsys.readouterr().out)["dry_run"] is dry_run


@pytest.mark.parametrize("argv", [["edit", "not-a-ref"], ["edit", "o/r#7", "--bogus"]])
def test_issue_edit_usage_errors(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["issue", *argv]) == 64
    assert capsys.readouterr().err.startswith("tbhbdev issue edit: ")
