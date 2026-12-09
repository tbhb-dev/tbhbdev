# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Parse and format pull request descriptions and trailers."""

import re
from typing import TYPE_CHECKING, cast

from tbhbdev.identity.commit.grammar import check_value
from tbhbdev.identity.records import as_dict
from tbhbdev.identity.trailers import (
    PARTS,
    identity_key,
    llm_trailers,
    merge_pr_trailers,
    replace_trailer_fields,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from tbhbdev.pull_request.draft import Checked


OPENED_KEY = "Opened-by"


PART_ATTR = re.compile(r"(?<![^\s;])part=([^\s;]+)")


# The line create writes, and any spelling of the key in a draft.
OPENED_LINE = re.compile(rf"{OPENED_KEY}: ")


# The line that names the issue note a pull request fixes.
NOTE_LINE = re.compile(r"Issue note `[^`\n]+`")


def body_of(rendered: Sequence[str]) -> str:
    """The description: everything after the title, trimmed."""
    return "\n".join(rendered[1:]).strip("\n") + "\n"


def trailer_lines(text: str, llm_line: re.Pattern[str]) -> list[tuple[str, str]]:
    """Match LLM trailer lines in Git's parsed trailer output."""
    found = (llm_line.match(line) for line in text.splitlines())
    return [(match[1], match[2]) for match in found if match]


def commit_messages(pages: Sequence[object], invalid: str) -> list[str]:
    """Read the commit messages in the order GitHub returned them."""
    messages: list[str] = []
    for page in pages:
        if not isinstance(page, list):
            raise SystemExit(invalid)
        for entry in cast("list[object]", page):  # pragma: no mutate
            item = as_dict(entry) or {}
            commit = as_dict(item.get("commit")) or {}
            message = commit.get("message")
            if not isinstance(message, str):
                raise SystemExit(invalid)
            messages.append(message)
    return messages


def opened_line(body: str) -> str | None:
    """The ``Opened-by`` line of a PR body's final paragraph, or None."""
    paragraph: list[str] = []
    for line in reversed(body.splitlines()):
        if line.strip():
            paragraph.append(line)
        elif paragraph:
            break
    return next((line for line in paragraph if OPENED_LINE.match(line)), None)


def note_line(body: str) -> str | None:
    """The ``Issue note`` line of a PR body: a line of its own, or None."""
    return next((line for line in body.splitlines() if NOTE_LINE.fullmatch(line)), None)


def with_part(value: str, part: str) -> str:
    """A trailer value with its ``part`` attribute set."""
    return replace_trailer_fields(value, {"part": part})


def check_body(body: str, resolvable: Collection[tuple[str, ...]]) -> None:
    """Refuse an attribution line with no valid part or no commit or run.

    ``resolvable`` holds the identity keys of the branch commits and the
    recorded runs.

    Raises:
        SystemExit: A line has no ``part`` from ``PARTS``, or its identity is
            not in ``resolvable``.
    """
    for key, value in llm_trailers(body):
        found = PART_ATTR.search(value)
        if not found or found[1] not in PARTS:
            error = f"{key}: {value}: needs a part from {', '.join(PARTS)}"
            raise SystemExit(error)
        if identity_key(value) not in resolvable:
            error = f"{key}: {value}: matches no commit or recorded run"
            raise SystemExit(error)


def description(
    checked: Checked,
    posting: str | None,
    found: Sequence[tuple[str, str]],
    opened_by: str | None = None,
    runs: Mapping[tuple[str, ...], str] | None = None,
) -> str:
    """The final body: the description plus the trailers as its last paragraph.

    ``opened_by``, when given, is the paragraph's first line. ``runs`` maps the
    identity key of each recorded run to its part. A line matching a branch
    commit is a build unless its run says otherwise; one matching only a run
    takes the run's part; one matching neither is left out.

    Raises:
        SystemExit: A trailer, or the posting agent's, fails the commit-trailer
            grammar, or a line in the final body fails ``check_body``.
    """
    runs = runs or {}
    values = [value for _, value in found] + ([posting] if posting else [])
    errors = [f"{value}: {why}" for value in values if (why := check_value(value))]
    if errors:
        raise SystemExit("invalid LLM trailer: " + "; ".join(errors))
    commits = {identity_key(value) for _, value in found}
    merged = [
        f"{key}: {with_part(value, runs.get(identity_key(value), 'build'))}"
        for key, value in merge_pr_trailers(found, posting)
        if identity_key(value) in commits | runs.keys()
    ]
    trailers = ([opened_by] if opened_by else []) + merged
    body = body_of(checked.rendered)
    if not trailers:
        return body
    text = body + "\n" + "\n".join(trailers) + "\n"
    check_body(text, commits | runs.keys())
    return text
