import json
from typing import TYPE_CHECKING

import pytest
lazy import pytest_mock

from tbhbdev import cli
from tbhbdev.content.model import Refused

if TYPE_CHECKING:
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


def test_issue_edit_dry_run_skips_trailers_and_criterion_labels(
    mocker: pytest_mock.MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    body = (
        "## Acceptance criteria\n\n"
        "criteria:\n- AC1: A body edit works.\n\n"
        "## Verification\n\n- V1: Run the dry run.\n\n"
        "Assisted-by: LLM harness=x;model=y;role=assisted\n"
        "Generated-by: LLM harness=unknown;model=unknown\n"
    )

    class Api:
        def rest(self, method: str, path: str, _payload: object = None) -> object:
            if path == "/repos/o/r":
                return {"full_name": "o/r", "visibility": "public"}
            assert method == "GET"
            return {"number": 7, "title": "T", "body": body}

    def vale(text: str) -> list[tuple[int, str]]:
        # The repository rules reject semicolons and colons.
        return [
            (number, "project.Rule: no")
            for number, line in enumerate(text.splitlines(), 1)
            if ";" in line or ":" in line
        ]

    mocker.patch(
        "tbhbdev.content.issues.resolve_client", autospec=True, return_value=Api()
    )
    mocker.patch("tbhbdev.content.issues._scan", autospec=True, return_value=None)
    mocker.patch(
        "tbhbdev.content.issue_client.vale_errors", autospec=True, side_effect=vale
    )
    argv = ["issue", "edit", "o/r#7", "--section", "Outcome=Done.", "--dry-run"]
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out)["changed_keys"] == ["body"]
