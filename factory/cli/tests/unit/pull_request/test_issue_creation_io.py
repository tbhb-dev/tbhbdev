# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Run `tbhbdev issue create` against the real Vale binary and repository rules."""

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from unit.pull_request.test_issue_creation import create_args as create_args  # noqa: PLC0414
from unit.pull_request.test_issue_creation import github as github  # noqa: PLC0414

from tbhbdev.pull_request import issue_creation
lazy from tbhbdev.content import issue_client
lazy from tbhbdev.support import tools, vale

if TYPE_CHECKING:
    from unit.pull_request.test_issue_creation import FakeGitHub

_PROG = "tbhbdev issue"

_RULES = Path(__file__).resolve().parents[5] / ".vale"
_HAS_VALE = shutil.which("vale") is not None and (_RULES / "tbhbdev").is_dir()


@pytest.mark.skipif(not _HAS_VALE, reason="vale or the repository rules are missing")
@pytest.mark.parametrize(
    ("sentence", "status"),
    [("Readers get reports.", 0), ("Readers get reports; they send.", 1)],
)
def test_create_dry_run_runs_real_vale_from_the_package_checkout(
    create_args: list[str],
    sentence: str,
    status: int,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tmp_path = Path(create_args[create_args.index("--body-file") + 1]).parent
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

    monkeypatch.setattr(tools, "root", package_root)
    monkeypatch.setattr(tools, "find_tool", find_tool)
    monkeypatch.setattr(issue_client, "vale_errors", vale.errors)
    body = tmp_path / "markdown.md"
    body.write_text(f"# Report\n\n## Outcome\n\n{sentence}\n", encoding="utf-8")
    args = [*create_args[:-1], "--dry-run"]
    args[args.index("--body-file") + 1] = str(body)
    args[1] = "--type=Change"
    assert issue_creation.main(args, _PROG) == status
    assert "POST /issues" not in github.calls
