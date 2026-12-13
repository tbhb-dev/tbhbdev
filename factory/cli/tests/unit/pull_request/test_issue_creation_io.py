# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Run `tbhbdev issue create` against the real Vale binary and repository rules."""

import shutil
from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.content import issue_client
from tbhbdev.pull_request import issue_creation
from tbhbdev.support import tools, vale

_REPO = "tbhb-dev/tbhbdev"
_PROG = "tbhbdev issue"
_RULES = Path(__file__).resolve().parents[5] / ".vale"
_HAS_VALE = shutil.which("vale") is not None and (_RULES / "tbhbdev").is_dir()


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
def test_create_dry_run_runs_real_vale_from_the_package_checkout(
    case: tuple[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sentence, refusal = case
    # An installed package finds its own checkout; the working directory has none.
    checkout = tmp_path / "checkout"
    shutil.copytree(_RULES, checkout / ".vale")
    (checkout / ".vale.ini").write_text(
        "StylesPath = .vale\nVocab = project, tbhbdev\n"
        "[*.md]\nBasedOnStyles = tbhbdev\n",
        encoding="utf-8",
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    root = tools.root

    def package_root(cwd: Path | None = None) -> Path:
        return checkout if cwd is not None else root(cwd)

    def find_tool(name: str, *, cwd: Path | None = None) -> str:
        assert cwd == checkout
        return str(shutil.which(name))

    mocker.patch.object(tools, "root", autospec=True, side_effect=package_root)
    mocker.patch.object(tools, "find_tool", autospec=True, side_effect=find_tool)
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
    mocker.patch.object(
        issue_creation.close.vet,
        "lint",
        autospec=True,
        return_value=issue_creation.close.vet.CheckResult(),
    )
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
