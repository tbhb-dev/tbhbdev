# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Exercise issue creation argument and draft validation."""

import argparse
import shutil
from typing import cast
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture, MockType

from tbhbdev.content import issue_client
from tbhbdev.pull_request import issue_creation
from tbhbdev.support import tools, vale
from tbhbdev.testing.fixtures import issue_lifecycle
lazy from tbhbdev.support.json import Json

create_args = issue_lifecycle.create_args

_REPO = "tbhb-dev/tbhbdev"
_PROG = "tbhbdev issue"
_STYLES = vale.PACKAGED / vale.PACKAGED_STYLES
_HAS_VALE = shutil.which("vale") is not None and (_STYLES / "tbhbdev").is_dir()


class PublicRepository:
    """Answer the repository lookup of a dry run."""

    def configure(self, _repo: str, **_options: object) -> None:
        """Accept the repository settings."""

    def rest(self, _method: str, _path: str) -> dict[str, str]:
        """Describe the public repository."""
        return {"full_name": _REPO, "visibility": "public"}


@pytest.mark.skipif(not _HAS_VALE, reason="vale or the repository rules are missing")
@pytest.mark.parametrize(
    "case",
    [
        ("Readers get reports.", ""),
        ("Readers get reports; they send.", "vale tbhbdev.Semicolons"),
    ],
)
def test_create_dry_run_runs_real_vale_from_the_installed_config(
    case: tuple[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sentence, refusal = case
    # An installed wheel carries the styles; the working directory has no checkout.
    # A small .vale.ini stands in for the pinned one, whose style packages sync
    # over the network.
    packaged = tmp_path / "packaged"
    shutil.copytree(_STYLES, packaged / vale.STYLES)
    (packaged / vale.VALE_INI).write_text(
        "StylesPath = .vale\nVocab = project, tbhbdev\n"
        "[*.md]\nBasedOnStyles = tbhbdev\n",
        encoding="utf-8",
    )
    (packaged / vale.PACKAGED_PINS).write_text("[tools]\n", encoding="utf-8")
    mocker.patch.object(vale, "installed_root", autospec=True, return_value=packaged)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    mocker.patch.object(
        tools, "find_tool", autospec=True, return_value=str(shutil.which("vale"))
    )
    mocker.patch.object(
        issue_client, "vale_errors", autospec=True, side_effect=vale.errors
    )
    mocker.patch(
        "tbhbdev.pull_request.issue_creation.GitHubClient",
        autospec=True,
        return_value=PublicRepository(),
    )
    mocker.patch.object(issue_creation, "_org_values", autospec=True, return_value={})
    mocker.patch("tbhbdev.content.issues._scan", autospec=True, return_value=None)
    mocker.patch.object(issue_creation.close, "trailer", autospec=True)
    mocker.patch.object(issue_creation.close, "validate_issue", autospec=True)
    body = tmp_path / "markdown.md"
    body.write_text(f"# Report\n\n## Outcome\n\n{sentence}\n", encoding="utf-8")
    args = [
        f"--repo={_REPO}",
        "--type=Change",
        "--title=Send reports to readers",
        "--body-file",
        str(body),
        "--dry-run",
    ]
    assert issue_creation.main(args, _PROG) == (1 if refusal else 0)
    assert refusal in capsys.readouterr().err


@pytest.mark.parametrize(
    ("options", "expected"),
    [(["P0", "P1"], "P1"), (["High", "Low"], "Low"), ([], "Low")],
)
def test_default_priority_is_an_offered_option(
    options: list[str], expected: str
) -> None:
    spec: Json = {"options": [{"name": name} for name in options]}
    assert issue_creation.default_priority({"Priority": spec}) == expected


def test_create_refuses_a_markdown_body_with_an_empty_title(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    github = mocker.patch.object(issue_creation, "GitHubClient", autospec=True)
    body = tmp_path / "body.md"
    body.write_text("# \n", encoding="utf-8")
    args = [f"--repo={_REPO}", "--type=Chore", "--title=Report", f"--body-file={body}"]
    assert issue_creation.main(args, _PROG) == 1
    assert (
        "Markdown must start with a nonempty level-one ATX heading"
        in capsys.readouterr().err
    )
    github.assert_not_called()


@pytest.mark.parametrize(
    "case",
    [
        ("---\nrelates_to: []\n# Report\n", "unterminated frontmatter"),
        ("---\n- one\n---\n# Report\n", "must be a mapping"),
    ],
)
def test_create_dry_run_refuses_invalid_frontmatter(
    create_args: list[str],
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str],
) -> None:
    text, message = case
    github = mocker.patch.object(issue_creation, "GitHubClient", autospec=True)
    body = Path(create_args[create_args.index("--body-file") + 1])
    body.write_text(text, encoding="utf-8")
    assert issue_creation.main([*create_args, "--dry-run"], _PROG) == 1
    assert message in capsys.readouterr().err
    github.assert_not_called()


def test_create_refuses_missing_work_project(
    create_args: list[str],
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    github = mocker.patch.object(
        issue_creation, "GitHubClient", autospec=True
    ).return_value
    github.rest.return_value = {"full_name": _REPO, "visibility": "public"}
    replies: list[Json] = [
        {"data": {"organization": {"issueFields": {"nodes": []}}}},
        {"data": {"organization": {"projectsV2": {"nodes": [{"title": "Other"}]}}}},
    ]
    github.graphql.side_effect = replies
    assert issue_creation.main(create_args, _PROG) == 1
    assert "no Work project" in capsys.readouterr().err
    github.rest.assert_called_once_with("GET", f"/repos/{_REPO}")


@pytest.mark.parametrize(
    ("flags", "message"),
    [
        (["--repo", "example/demo", "--status", "Todo"], "require --repo"),
        (["--field", "Priority"], "expected NAME=VALUE"),
        (["--field", "Work status=Todo"], "use --status"),
    ],
)
def test_create_refuses_invalid_options(
    create_args: list[str],
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
    message: str,
) -> None:
    with pytest.raises(SystemExit, match=r"^2$"):
        issue_creation.main([*create_args, *flags], _PROG)
    assert message in capsys.readouterr().err


@pytest.mark.usefixtures("create_args")
def test_markdown_draft_of_a_type_without_a_schema_is_not_linted(
    capsys: pytest.CaptureFixture[str],
) -> None:
    lint = cast("MockType", issue_creation.close.vet.lint)
    args = argparse.Namespace(type="Request", parent=None, title="Pick a queue")
    issue_creation.close.validate_issue(args, "# Pick a queue\n")
    assert capsys.readouterr().err == "no schema check for type Request\n"
    lint.assert_not_called()
