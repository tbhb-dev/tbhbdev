# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from lint.private import check_closing_references as checker

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "keyword",
    [
        "close",
        "CLOSES",
        "closed",
        "fix",
        "Fixes",
        "fixed",
        "resolve",
        "resolves",
        "resolved",
    ],
)
@pytest.mark.parametrize(
    "reference",
    [
        "#123",
        "GH-123",
        "gh-123",
        "other-org/example_repo.v2#456",
        "https://github.com/owner/repo/issues/789",
        "http://github.com/owner/repo/issues/789",
        "https://www.github.com/owner/repo/issues/789",
        "http://www.github.com/owner/repo/issues/789",
        "<https://github.com/owner/repo/issues/789>",
        "<http://github.com/owner/repo/issues/789>",
        "<https://www.github.com/owner/repo/issues/789>",
        "<https://github.com/owner/repo/issues/789#issuecomment-1>",
        "<https://github.com/owner/repo/issues/789/>",
        "<https://github.com/owner/repo/issues/789?foo=bar>",
    ],
)
def test_closing_keyword_with_issue_reference(keyword: str, reference: str) -> None:
    assert checker.CLOSING_REFERENCE.search(f"This {keyword} {reference}.")


@pytest.mark.parametrize(
    "text",
    [
        "Supersedes #123",
        "Supersedes GH-123",
        "prefix #123",
        "Fix the test in #123",
        "Fix gh-pages",
        "Fix owner/repoGH-123",
        "Issue: owner/repo#123",
        "Closed #123abc",
        "Closed GH-123abc",
        "Resolve https://example.com/owner/repo/issues/123",
        "Resolve http://example.com/owner/repo/issues/123",
        "Resolve https://www.github.com.example.com/owner/repo/issues/123",
        "Resolve <https://example.com/owner/repo/issues/123>",
        "Resolve <https://github.com/owner/repo/issues/123abc>",
        "Resolve <https://github.com/owner/repo/issues/123",
        "Resolve <https://github.com/owner/repo/issues/123 foo>",
    ],
)
def test_other_text_is_allowed(text: str) -> None:
    assert not checker.CLOSING_REFERENCE.search(text)


def test_keyword_with_colon_and_line_break() -> None:
    assert checker.CLOSING_REFERENCE.search("FIXES:\r\n\t#123")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "--quiet"], check=True)
    return tmp_path


def commit(message: str) -> str:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--quiet",
            "--allow-empty",
            "--no-gpg-sign",
            "-m",
            message,
        ],
        check=True,
    )
    return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()


@pytest.mark.parametrize("location", ["title", "body", "commit", "clean", "empty body"])
def test_pull_request_event(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    location: str,
) -> None:
    base = commit("Fixes #123")
    changed = commit("Change\n\nResolve #456" if location == "commit" else "Change")
    head = commit("Follow-up")
    event = repo / "event.json"
    event.write_text(
        json.dumps(
            {
                "pull_request": {
                    "title": "Close #456" if location == "title" else "Fix",
                    "body": {"body": "Closes: owner/repo#456", "empty body": None}.get(
                        location, "#456"
                    ),
                    "base": {"sha": base},
                    "head": {"sha": head},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))

    if location in {"clean", "empty body"}:
        assert checker.main() == 0
        assert not capsys.readouterr().out
    else:
        assert checker.main() == 1
        source = (
            f"commit {changed}" if location == "commit" else f"pull request {location}"
        )
        assert source in capsys.readouterr().out
