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
        "www.github.com/owner/repo/issues/789",
        "<https://github.com/owner/repo/issues/789>",
        "<http://github.com/owner/repo/issues/789>",
        "<https://www.github.com/owner/repo/issues/789>",
        "<https://github.com/owner/repo/issues/789#issuecomment-1>",
        "<https://github.com/owner/repo/issues/789/>",
        "<https://github.com/owner/repo/issues/789?foo=bar>",
    ],
)
def test_closing_keyword_with_issue_reference(keyword: str, reference: str) -> None:
    assert checker.has_closing_reference(f"This {keyword} {reference}.")


@pytest.mark.parametrize(
    "text",
    [
        "_Fixes #123_",
        "__Fixes #123__",
        "**Fixes** #123",
        "**Fixes:** #123",
        "**Fixes**: #123",
        "*Fixes* #123",
        "_Fixes_ #123",
        "Fixes **#123**",
        "Fixes *#123*",
        "Fixes _#123_",
        "Fixes _other-org/example_repo.v2#456_",
        "~~Fixes~~ #123",
        "Fixes [#123](https://github.com/owner/repo/issues/123)",
        "Fixes [owner/repo#123](https://github.com/owner/repo/issues/123)",
        "Fixes [issue](https://github.com/owner/repo/issues/123)",
        "Fixes [issue](https://github.com/owner/repo/issues/123 (title))",
        r"Fixes [issue \[1\]](https://github.com/owner/repo/issues/123)",
        "Fixes [issue](<https://github.com/owner/repo/issues/123#issue-1>)",
        'Fixes [issue](https://github.com/owner/repo/issues/123 "title")',
        "Fixes [issue][1]\n\n[1]: https://github.com/owner/repo/issues/123",
        "Fixes [issue][1]\n\n[1]: https://github.com/owner/repo/issues/123 (title)",
        "Fixes [issue][1]\n\n[1]: https://github.com/owner/repo/issues/123\n[1]: https://example.com",
        "Fixes [my  issue]\n\n[my issue]: https://github.com/owner/repo/issues/123",
        "Fixes [my\nissue]\n\n[my issue]: https://github.com/owner/repo/issues/123",
        "Fixes [issue][ref\n 1]\n\n[ref  1]: https://github.com/owner/repo/issues/123",
        "Fixes [issue][]\n\n[issue]: <https://github.com/owner/repo/issues/123>",
        'Fixes [issue]\n\n[issue]: https://github.com/owner/repo/issues/123 "title"',
        "[Fixes #123](https://example.com)",
        'Fixes <a href="https://github.com/owner/repo/issues/123">#123</a>',
        'Fixes <a href=" https://github.com/owner/repo/issues/123 ">issue</a>',
        "Fixes <a href=' https://github.com/owner/repo/issues/123 '>issue</a >",
        "Fixes <a href='https://www.github.com/owner/repo/issues/123'>issue</a>",
        "Fixes <a href=https://github.com/owner/repo/issues/123>issue</a>",
        "<b>Fixes</b> #123",
        "<strong>Fixes:</strong> <em>#123</em>",
        "Fixes <!-- note --> #123",
        "Fixes &#35;123",
        "Fixes&colon; #123",
        "Fixes<br>#123",
        "Fixes<br />owner/repo#123",
        "Fixes\\\n#123",
        r"Fixes\: #123",
        r"Fixes \#123",
        "Fixes&nbsp;#123",
        "Fixes\u00a0#123",
        "> Fixes\n> #123",
        "> > Closes\n> > owner/repo#123",
    ],
)
def test_formatted_closing_references_are_rejected(text: str) -> None:
    assert checker.has_closing_reference(text)


@pytest.mark.parametrize(
    "text",
    [
        "Supersedes #123",
        "Supersedes GH-123",
        "prefix #123",
        "my_fix #123",
        "my__fix #123",
        "Fix the test in #123",
        "Fix gh-pages",
        "Fix owner/repoGH-123",
        "Issue: owner/repo#123",
        "Closed #123abc",
        "Closed #123_abc",
        "Closed GH-123abc",
        "Resolve https://example.com/owner/repo/issues/123",
        "Resolve http://example.com/owner/repo/issues/123",
        "Resolve https://www.github.com.example.com/owner/repo/issues/123",
        "Resolve www.github.com.example.com/owner/repo/issues/123",
        "Resolve <https://example.com/owner/repo/issues/123>",
        "Resolve <https://github.com/owner/repo/issues/123abc>",
        "Resolve <https://github.com/owner/repo/issues/123",
        "Resolve <https://github.com/owner/repo/issues/123 foo>",
        "Resolve <www.github.com/owner/repo/issues/123>",
        "Fixes [section](#123)",
        "Fixes [unlinked]",
        "Resolve [issue](https://example.com/owner/repo/issues/123)",
        "Resolve [issue](<https://github.com/owner/repo/issues/123abc>)",
        "Resolve [issue][1]\n\n[1]: https://example.com/owner/repo/issues/123",
        "See [fixes]\n\n[fixes]: https://github.com/owner/repo/issues/123",
        'Fixes <a href="https://example.com/owner/repo/issues/123">issue</a>',
        'Fixes <a href="#123">section</a>',
        "Fixes other_org/example_repo.v2#456",
        "Fixes [issue][1]\n\n[1]: https://example.com\n[1]: https://github.com/owner/repo/issues/123",
        "Fix<br>the test in #123",
        r"my\_fix #123",
        r"Fixes \\#123",
        r"Fixes \[issue\](https://github.com/owner/repo/issues/123)",
    ],
)
def test_other_text_is_allowed(text: str) -> None:
    assert not checker.has_closing_reference(text)


def test_keyword_with_colon_and_line_break() -> None:
    assert checker.has_closing_reference("FIXES:\r\n\t#123")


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
