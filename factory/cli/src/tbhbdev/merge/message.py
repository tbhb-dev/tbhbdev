# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Assemble and validate the subject, body and trailers of a merge commit."""

import re
from dataclasses import dataclass
from itertools import takewhile
from typing import TYPE_CHECKING

from tbhbdev.merge.body import MarkdownLine

if TYPE_CHECKING:
    from collections.abc import Sequence
    from re import Pattern


ISSUE_KEY = "Issue"
_ISSUE_REPO = r"[A-Za-z0-9][A-Za-z0-9-]*/(?!\.+(?:/|#))[A-Za-z0-9_.-]+"
ISSUE_LINE = re.compile(rf"^{ISSUE_KEY}:[ \t]+({_ISSUE_REPO}#[1-9][0-9]*)[ \t]*$")


def issue_reference(line: str) -> str | None:
    """The validated ``owner/repo#N`` from an ``Issue:`` line, or None."""
    found = ISSUE_LINE.fullmatch(line)
    return found[1] if found else None


@dataclass(frozen=True)
class Message:
    """A commit message: the subject and the body that follows it."""

    subject: str
    body: str

    def text(self) -> str:
        """The whole message as git stores it."""
        return f"{self.subject}\n\n{self.body}" if self.body else f"{self.subject}\n"


def is_blank(line: MarkdownLine) -> bool:
    """Whether a scanned line has no text or fenced code."""
    return not line.code and not line.text.strip()


def drop_opened[T: MarkdownLine](
    lines: Sequence[T], trailer: Pattern[str], opened: Pattern[str]
) -> list[T]:
    """The lines without the ``Opened-by`` line of the final trailer paragraph.

    The paragraph is the trailing run of LLM trailer and ``Opened-by`` lines
    after a blank line. Anywhere else, ``Opened-by`` stays for
    the body scan to report.
    """
    end = len(lines)
    while end and is_blank(lines[end - 1]):
        end -= 1
    run = takewhile(
        lambda line: trailer.match(line.text) or opened.match(line.text),
        reversed(lines[:end]),
    )
    start = end - len(list(run))
    if start and not is_blank(lines[start - 1]):
        return list(lines)
    return [
        line
        for index, line in enumerate(lines)
        if not (start <= index and opened.match(line.text))
    ]


def split_issue[T: MarkdownLine](
    lines: Sequence[T],
    trailer: Pattern[str],
    opened: Pattern[str],
) -> tuple[list[T], str | None]:
    """Validate and separate one final Issue reference from the body lines.

    Only a line in the final trailer paragraph (or its own final paragraph) is
    treated as an Issue trailer; prose and fenced code are left untouched.
    """
    end = len(lines)
    while end and is_blank(lines[end - 1]):
        end -= 1
    if not end or lines[end - 1].code:
        return list(lines), None
    last = lines[end - 1]
    prefix = f"{ISSUE_KEY}:"
    if not last.text.startswith(prefix):
        return list(lines), None
    if end > 1:
        prev = lines[end - 2]
        if not prev.code and prev.text.startswith(prefix):
            error = f"invalid Issue trailer: only one {ISSUE_KEY} line is allowed"
            raise SystemExit(error)
        if not is_blank(prev) and (
            prev.code or not (trailer.match(prev.text) or opened.match(prev.text))
        ):
            return list(lines), None
    ref = issue_reference(last.text)
    if ref is None:
        error = f"invalid Issue trailer: must be {ISSUE_KEY}: OWNER/REPO#N"
        raise SystemExit(error)
    return list(lines[: end - 1]), f"{ISSUE_KEY}: {ref}"


def split_trailers[T: MarkdownLine](
    lines: Sequence[T], trailer: Pattern[str]
) -> tuple[list[T], list[T]]:
    """Split off the body's final paragraph when it is all LLM trailers."""
    end = len(lines)
    while end and is_blank(lines[end - 1]):
        end -= 1
    start = end
    while start and not lines[start - 1].code and trailer.match(lines[start - 1].text):
        start -= 1
    if start == end or (start and not is_blank(lines[start - 1])):
        return list(lines), []
    return list(lines[:start]), list(lines[start:end])


def check_subject(subject: str, problems: Sequence[str]) -> None:
    """Report all subject problems, including the result of the commit linter."""
    if problems:
        error = f"the commit subject {subject!r} fails: {'; '.join(problems)}"
        raise SystemExit(error)


def check_round_trip(parsed: str, trailers: Sequence[str]) -> None:
    """Require git's parsed trailer block to match the trailers that were written."""
    if parsed != "\n".join(trailers) + "\n":
        reason = f"git interpret-trailers --parse read back: {parsed!r}"
        error = f"the trailer block did not survive the message: {reason}"
        raise SystemExit(error)


def assemble(subject: str, parts: Sequence[str], trailers: Sequence[str]) -> Message:
    """Join the rendered sections and add the trailers as the final block."""
    blocks = [*parts, "\n".join(trailers)] if trailers else parts
    return Message(subject, "\n\n".join(blocks) + "\n" if blocks else "")
