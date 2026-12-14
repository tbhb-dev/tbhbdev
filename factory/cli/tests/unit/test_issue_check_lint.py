from typing import TYPE_CHECKING

from tbhbdev import issue_check
from tbhbdev.content import vet

if TYPE_CHECKING:
    import pytest
    from pytest_mock import MockerFixture


def test_lint_draft_strips_trailing_receipt_markers_for_change(
    mocker: MockerFixture,
) -> None:
    spy = mocker.patch.object(
        vet, "lint", autospec=True, return_value=vet.CheckResult()
    )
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
    assert spy.call_args.args[0] == body.rstrip()

    with_html = f"{body}\n<!-- custom html comment -->\n"
    issue_check.lint_draft(with_html, "change", vet.SCHEMAS)
    assert spy.call_args.args[0] == with_html


def test_run_accepts_published_titled_change_issue(
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    title = "Rotate edge certificate on proxy"
    prose = (
        f"# {title}\n\n"
        "## Change\n\nInstall the new certificate and reload the proxy.\n\n"
        "## Rollback\n\nRestore the previous certificate and reload.\n\n"
        "## Approver\n\nThe operations lead approved this rotation."
    )
    marker = "<!-- tbhbdev-issue-id:019b1234-5678-7000-8000-000000000001 -->"
    body = f"{prose}\n\n{marker}\n"

    class Client:
        def rest(self, _method: str, _path: str) -> dict[str, object]:
            return {
                "title": title,
                "body": body,
                "type": {"name": "Change"},
                "labels": [{"name": "area:factory"}],
            }

    spy = mocker.patch.object(
        vet, "lint", autospec=True, return_value=vet.CheckResult()
    )
    monkeypatch.setattr("tbhbdev.issue_check.GitHubClient", Client)
    assert issue_check.run("o/r#1", json_output=True) == 0
    assert '"outcome": "pass"' in capsys.readouterr().out
    assert spy.call_args.args[0] == prose

    body = prose.replace(f"# {title}", "# Different heading")
    assert issue_check.run("o/r#1", json_output=True) == 0
    assert spy.call_args.args[0] == f"# {title}\n\n{body}"
