"""Check an issue title with Vale and the secret scan before it is sent."""

from typing import TYPE_CHECKING

from tbhbdev.content import issues as content
from tbhbdev.content.issue_client import GitHubClient, visibility
from tbhbdev.pull_request import prose as pr_prose

if TYPE_CHECKING:
    from tbhbdev.content.issue_client import IssueRef


def refuse_vale(title: str | None) -> None:
    """Refuse a title that Vale flags, or when Vale cannot run."""
    if not title:
        return
    try:
        problems = pr_prose.lint([title], 1, vale_only=True)
    except (OSError, SystemExit) as exc:
        msg = f"cannot lint the issue title: {exc}"
        raise content.Refused(msg) from None
    if problems:
        details = "; ".join(text for _, text in problems)
        msg = f"refusing issue title: {details}"
        raise content.Refused(msg)


def scan(api: GitHubClient, ref: IssueRef, title: str | None) -> None:
    """Refuse a title that holds a secret or a private reference."""
    if title:
        repo = f"{ref.owner}/{ref.repo}"
        content.check_text(api, title, "issue title", visibility(api, repo), repo=repo)
