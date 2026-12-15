# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Run `tbhbdev issue create` against the real Vale binary and repository rules."""

import shutil
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.content import issue_client
from tbhbdev.pull_request import issue_creation
from tbhbdev.support import tools, vale
lazy from tbhbdev.support.json import Json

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
    mocker.patch.object(
        issue_creation, "_org_values", autospec=True, return_value=({}, "Backlog")
    )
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
