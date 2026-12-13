from typing import TYPE_CHECKING

from tbhbdev import issue_check
from tbhbdev.content import vet

if TYPE_CHECKING:
    import pytest


def test_lint_draft_strips_trailing_receipt_markers_for_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    def lint(text: str, *_a: object, **_kw: object) -> vet.CheckResult:
        seen.append(text)
        return vet.CheckResult()

    monkeypatch.setattr("tbhbdev.issue_check.vet.lint", lint)
    body = (
        "# Rotate edge certificate on proxy\n\n"
        "## Change\n\nInstall the new certificate and reload the proxy.\n\n"
        "## Rollback\n\nRestore the previous certificate and reload.\n\n"
        "## Approver\n\nThe operations lead approved this rotation.\n"
    )
    marked = (
        f"{body}\n"
        "<!-- tbhbdev-issue-id:019b1234-5678-7000-8000-000000000001 -->\n\n"
        "<!-- tbhbdev-issue:0123456789abcdef0123456789abcdef -->\n"
    )
    assert issue_check.lint_draft(marked, "change", vet.SCHEMAS).refusals == ()
    assert seen[-1] == body.rstrip()

    with_html = f"{body}\n<!-- custom html comment -->\n"
    issue_check.lint_draft(with_html, "change", vet.SCHEMAS)
    assert seen[-1] == with_html
