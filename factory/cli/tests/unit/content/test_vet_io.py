"""Metadata checks for Change, Problem and Decision issues with the real CUE schemas."""

import sys
from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import cli, issue_check

SCHEMAS = Path(__file__).resolve().parents[3] / "schemas"
TESTDATA = Path(__file__).resolve().parents[3] / "src/tbhbdev/pm/schemas/testdata"


@pytest.mark.parametrize(
    ("field", "valid", "invalid"),
    [
        ("severity", "SEV3", "SEV9"),
        ("recurrence", "Recurring", '["Recurring"]'),
    ],
)
def test_problem_metadata_rejects_invalid_fields(
    field: str, valid: str, invalid: str
) -> None:
    text = (TESTDATA / "problem" / "recurring.valid.md").read_text(encoding="utf-8")
    assert issue_check.lint_draft(text, "problem", SCHEMAS).refusals == ()
    result = issue_check.lint_draft(
        text.replace(f"{field}: {valid}", f"{field}: {invalid}"), "problem", SCHEMAS
    )
    assert f"metadata.fields.{field}" in [f.path for f in result.refusals]


@pytest.mark.parametrize(
    ("kind", "fixtures", "reported"),
    [
        ("change", ("blocked-by.valid", "missing-rollback.invalid"), "rollback"),
        ("problem", ("recurring.valid", "recurrence-missing.invalid"), "recurrence"),
        ("decision", ("options.valid", "authority-missing.invalid"), "metadata"),
        ("decision", ("options.valid", "options-one.invalid"), "options"),
    ],
)
def test_lint_stdin_checks_the_type_metadata(
    kind: str,
    fixtures: tuple[str, str],
    reported: str,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    texts = [
        (TESTDATA / kind / f"{fixture}.md").read_text(encoding="utf-8")
        for fixture in fixtures
    ]
    mocker.patch.object(sys.stdin, "read", autospec=True, side_effect=texts)

    def lint_stdin() -> tuple[int, list[str]]:
        code = cli.main(["issue", "lint", "-", "--type", kind])
        return code, capsys.readouterr().out.splitlines()

    code, lines = lint_stdin()
    assert (code, lines[-1]) == (0, "0 errors, 0 warnings.")

    code, lines = lint_stdin()
    errors = [line for line in lines if line.startswith("error ")]
    assert code == 1
    assert any(reported in line.casefold() for line in errors), lines
