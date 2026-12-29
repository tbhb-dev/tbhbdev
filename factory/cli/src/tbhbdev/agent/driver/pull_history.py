# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Collect a pull request's issues, earlier reviews and checks as text."""

import re
from collections import defaultdict
from typing import TYPE_CHECKING, cast

from tbhbdev.agent.decisions import repo
from tbhbdev.agent.model import Invalid
from tbhbdev.support import tools
from tbhbdev.support.json import as_dict, from_json

if TYPE_CHECKING:
    from tbhbdev.support.json import JSON

PER_PAGE = 100
PAGE_LIMIT = 10
OPERATOR = "tbhb"
REVIEWERS = frozenset({"tbhb-dev-agent-reviews[bot]", OPERATOR})
_NAME = rf"{repo.OWNER.pattern}/{repo.REPO.pattern}"
# The line that the tools write, or a link anywhere in the text.
ISSUE = re.compile(
    rf"\bIssue:[ \t]*(?P<line>{_NAME}#[1-9][0-9]*)"
    rf"|https://github\.com/(?P<link>{_NAME}/issues/[1-9][0-9]*)"
)


def _read(path: str) -> object:
    done = tools.gh(["api", path])
    if done.returncode != 0:
        message = f"cannot read {path}: {' '.join(done.stderr.split())}"
        raise Invalid(message)
    try:
        return from_json(done.stdout)
    except ValueError as exc:
        message = f"cannot read {path}: gh returned no JSON"
        raise Invalid(message) from exc


def _pages(path: str, key: str | None = None) -> list[JSON]:
    """Every item of a list; ``key`` names the list where the answer is an object."""
    found: list[JSON] = []
    for page in range(1, PAGE_LIMIT + 1):
        data = _read(f"{path}?per_page={PER_PAGE}&page={page}")
        items = cast("list[JSON]", cast("JSON", data)[key] if key else data)
        found.extend(items)
        if len(items) < PER_PAGE:
            return found
    message = f"cannot read {path}: it fills {PAGE_LIMIT} pages, so there may be more"
    raise Invalid(message)


def _login(item: JSON) -> str:
    # GitHub sends a null user for some accounts that are gone.
    return str((as_dict(item.get("user")) or {}).get("login"))


def _author(item: JSON) -> str:
    login = _login(item)
    return f"{login} (the operator)" if login == OPERATOR else login


def _issues(repository: str, body: str) -> str:
    texts: list[str] = []
    refs: dict[str, str] = {}
    for match in ISSUE.finditer(body):
        ref = match["line"] or match["link"].replace("/issues/", "#")
        refs.setdefault(ref.casefold(), ref)
    for ref in refs.values():
        named, _, number = ref.partition("#")
        if named.casefold() != repository.casefold():
            texts.append(f"{ref}: in another repository, so its text is left out.")
            continue
        issue = cast("JSON", _read(f"repos/{repository}/issues/{number}"))
        texts.append(f"{ref}: {issue['title']}\n\n{issue['body'] or ''}")
    return "\n\n".join(texts) or "The description names no issue."


def _comment(comment: JSON) -> str:
    where = str(comment["path"])
    if comment.get("line") is not None:
        where += f":{comment['line']}"
    elif comment.get("original_line") is not None:
        where += f":{comment['original_line']} (outdated)"
    parent = comment.get("in_reply_to_id")
    reply = f", a reply to {parent}" if parent else ""
    head = f"Comment {comment['id']} by {_author(comment)} on {where}{reply}"
    return f"{head}\n{comment['body']}"


def _reviews(pull: str) -> str:
    """The reviews by the reviews App and the operator, newest first."""
    reviews = [r for r in _pages(f"{pull}/reviews") if _login(r) in REVIEWERS]
    comments: defaultdict[object, list[str]] = defaultdict(list)
    for comment in _pages(f"{pull}/comments"):
        comments[comment["pull_request_review_id"]].append(_comment(comment))
    texts = [
        "\n\n".join(
            [
                (
                    f"Review {r['id']} by {_author(r)}\nState: {r['state']}\n"
                    f"Commit: {r['commit_id']}\nDate: {r.get('submitted_at')}"
                ),
                str(r["body"] or "(no text)"),
                *comments[r["id"]],
            ]
        )
        # GitHub lists reviews oldest first.
        for r in reversed(reviews)
    ]
    return "\n\n".join(texts) or "There is no earlier review."


def _checks(repository: str, head: str) -> str:
    runs = _pages(f"repos/{repository}/commits/{head}/check-runs", "check_runs")
    lines = [f"{run['name']}: {run['conclusion'] or run['status']}" for run in runs]
    return "\n".join(lines) or "There is no check at the head."


def material(
    repository: str, number: int, body: str, head: str
) -> tuple[tuple[str, str], ...]:
    """A title and a text for each of the issues, earlier reviews and checks.

    ``repository`` is the pull request's ``OWNER/REPO`` and ``body`` its
    description.

    Raises:
        Invalid: A read fails, or a list has too many pages.
    """
    return (
        ("Issues", _issues(repository, body)),
        ("Earlier reviews", _reviews(f"repos/{repository}/pulls/{number}")),
        ("Checks at the head", _checks(repository, head)),
    )
