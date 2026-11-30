# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Read commit linter and Git results while building a merge message."""

from tbhbdev.identity.commit.grammar import LINE, check_message
from tbhbdev.merge.body import WIDTH, Syntax, render_body
from tbhbdev.merge.message import (
    Message,
    assemble,
    check_round_trip,
    check_subject,
    check_trailers,
    drop_opened,
    split_trailers,
)
from tbhbdev.pull_request.body import (
    FENCE,
    INLINE_CODE,
    UNFINISHED_MARK,
    fence_flags,
    heading_of,
    is_blank,
    scan,
    split_blocks,
    trailer_problems,
)
from tbhbdev.pull_request.description import OPENED_LINE
from tbhbdev.pull_request.prose import title_problems
from tbhbdev.pull_request.tools import GIT, find_tool, run

SYNTAX = Syntax(FENCE, INLINE_CODE, heading_of)
REQUIRED_SECTIONS = ("Why", "Behavior change", "Verification")


def require_final_body(body: str) -> None:
    """Refuse a body that still marks the work unfinished or lacks a section."""
    first = next((line for line in body.splitlines() if line.strip()), "")
    if first.strip() == UNFINISHED_MARK:
        error = "not merging: the PR body is still the rescue placeholder"
        raise SystemExit(error)
    lines, _ = scan(body.splitlines(), 1)
    _, blocks, _ = split_blocks(lines)
    filled = {block.heading for block in blocks if not all(map(is_blank, block.lines))}
    missing = [name for name in REQUIRED_SECTIONS if name not in filled]
    if missing:
        error = f"not merging: the PR body lacks {', '.join(missing)}"
        raise SystemExit(error + "; write them with tbhbdev alpha pr edit")


def build_message(
    title: str, number: int, body: str, *, agent: bool = False
) -> Message:
    """Check the message and confirm Git can read back the trailers."""
    subject = f"{title} (#{number})"
    check_subject(subject, title_problems(subject, WIDTH))
    raw = body.splitlines()
    lines, _ = scan(raw, 1)
    _, unclosed = fence_flags(raw)
    if unclosed is not None:
        error = (
            f"the PR body is malformed: line {unclosed + 1}: code fence is never closed"
        )
        raise SystemExit(error)
    rest, trailers = split_trailers(drop_opened(lines, LINE, OPENED_LINE), LINE)
    stray = [why for _, why in trailer_problems(rest, LINE)]
    check_trailers(trailers, stray, check_message("\n".join(trailers)), agent=agent)
    preamble, blocks, _ = split_blocks(rest)
    sections = [("", preamble), *((block.heading, block.lines) for block in blocks)]
    message = assemble(subject, render_body(sections, SYNTAX), trailers)
    if trailers:
        done = run(
            [find_tool(GIT), "interpret-trailers", "--parse"], stdin=message.text()
        )
        check_round_trip(done.stdout, trailers)
    return message
