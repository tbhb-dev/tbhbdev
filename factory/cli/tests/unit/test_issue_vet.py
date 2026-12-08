"""The vault text vetting refuses a secret or a Vale error before a note changes."""

import argparse
from pathlib import Path

import pytest

from tbhbdev import gitleaks_check, issue_vet
from tbhbdev.content_model import Refused

CANARY = "canary-secret-value"
TITLE_CASE_HEADING = "## A Title Case Heading"
type Lint = list[tuple[int, str]]


def _write(title: str | None, body: str | None) -> argparse.Namespace:
    """A comment when there is a body, otherwise an update."""
    return argparse.Namespace(
        verb="update" if body is None else "comment", title=title, body=body
    )


@pytest.fixture
def linted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    """Replace gitleaks and Vale: the canary is a secret, 'flagged' a Vale error.

    Returns the bodies Vale linted.
    """
    bodies: list[str] = []

    def git(*_args: str) -> tuple[int, str]:
        return 0, str(tmp_path)

    def resolve(name: str, *_args: object, **_kwargs: object) -> str:
        return name

    def scan_text(text: str, what: str, **_kwargs: object) -> None:
        if CANARY in text:
            message = f"{what}: finding"
            raise gitleaks_check.ScanRefused(message, kind="finding")

    def lint(lines: list[str], _first: int, **kwargs: object) -> Lint:
        assert kwargs == {
            "path": Path(".github/ISSUE_COMMENT.md"),
            "drop": frozenset(),
            "vale_only": True,
        }
        bodies.append("\n".join(lines))
        if "missing" in bodies[-1]:
            message = "missing lint config"
            raise SystemExit(message)
        if bodies[-1] == TITLE_CASE_HEADING:
            return [(1, "vale project.HeadingTitleCase")]
        return [(1, "vale error")] if "flagged" in bodies[-1] else []

    monkeypatch.setattr("tbhbdev.issue_vet.git", git)
    monkeypatch.setattr("tbhbdev.issue_vet.resolve", resolve)
    monkeypatch.setattr("tbhbdev.issue_vet.gitleaks_check.scan_text", scan_text)
    monkeypatch.setattr("tbhbdev.issue_vet.pr_prose.lint", lint)
    return bodies


@pytest.mark.usefixtures("linted")
@pytest.mark.parametrize(
    ("title", "body", "message"),
    [
        (None, f"token {CANARY}", "issue comment: finding"),
        (f"token {CANARY}", None, "issue title: finding"),
        (None, "a flagged phrase", "prose findings\nline 1: vale error"),
        (
            None,
            TITLE_CASE_HEADING,
            r"prose findings\nline 1: vale project\.HeadingTitleCase",
        ),
        (None, "missing config", "cannot check the issue note text"),
    ],
)
def test_vet_refuses_flagged_text(
    title: str | None, body: str | None, message: str
) -> None:
    with pytest.raises(Refused, match=message):
        issue_vet.vet(_write(title, body))


def test_vet_passes_clean_text_and_lints_only_the_body(linted: list[str]) -> None:
    issue_vet.vet(_write("Clean title", "Fine."))
    issue_vet.vet(_write("Clean title", None))

    assert linted == ["Fine."]
