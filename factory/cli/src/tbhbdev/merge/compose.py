# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Vet a composed merge message with CUE, the commit linter, and Git."""

from typing import TYPE_CHECKING

from tbhbdev import cue_runtime
from tbhbdev.content import pull_request as pr_schema
from tbhbdev.identity.commit.grammar import LINE
from tbhbdev.merge.body import WIDTH, Syntax, render_body
from tbhbdev.merge.message import (
    Message,
    assemble,
    check_round_trip,
    check_subject,
    drop_opened,
    split_issue,
    split_trailers,
)
from tbhbdev.pull_request.body import (
    INLINE_CODE,
    fence_flags,
    heading_of,
    is_blank,
    scan,
    split_blocks,
    trailer_problems,
)
from tbhbdev.pull_request.description import OPENED_LINE
from tbhbdev.pull_request.metadata import ISSUE_KEY, issue_reference
from tbhbdev.pull_request.prose import title_problems
from tbhbdev.support.tools import GIT, find_tool, run

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tbhbdev.pull_request.body import Line, Problem
    from tbhbdev.support.json import JSON

SYNTAX = Syntax(INLINE_CODE, heading_of)


def require_final_body(refusals: dict[tuple[str, ...], str], number: int) -> None:
    """Report remaining refusals after the trailer paragraph is checked."""
    fields = {path[0] for path in refusals}
    if fields & {"has_message", "subject"}:
        error = (
            f"not merging PR #{number}: the merge commit would get "
            "GitHub's default message, not the cleaned PR body"
        )
        raise SystemExit(error)
    if "first_line" in fields:
        error = "not merging: the PR body is still the rescue placeholder"
        raise SystemExit(error)
    missing = [path[1] for path in refusals if path[0] == "_required_sections"]
    if missing:
        error = f"not merging: the PR body lacks {', '.join(missing)}"
        raise SystemExit(error + "; write them with tbhbdev pr edit")
    if refusals:
        path, why = next(iter(refusals.items()))
        error = f"not merging PR #{number}: {'.'.join(path)}: {why}"
        raise SystemExit(error)


def check_trailers(
    refusals: dict[tuple[str, ...], str],
    stray: Sequence[Problem],
    final: Sequence[Line],
) -> None:
    """Report CUE trailer refusals using the original body lines."""
    problems = []
    if ("facts", "stray_trailers") in refusals:
        problems += [f"line {line}: {why}" for line, why in stray]
    for path, why in refusals.items():
        match path:
            case ("trailers",):
                problems.append("agent PR is missing final trailer paragraph")
            case ("trailers", index, *_):
                line = final[int(index)]
                problems.append(f"invalid trailer block: line {line.no}: {why}")
            case ("_trailer_order", *_):
                problems.append("Generated-by must come before Assisted-by")
            case _:
                continue
    if problems:
        error = "the PR body cannot be merged as is: " + "; ".join(
            dict.fromkeys(problems)
        )
        raise SystemExit(error + "; add a valid trailer paragraph with tbhbdev pr edit")


def build_message(title: str, number: int, body: str, *, kind: str) -> Message:
    """Check the message and confirm Git can read back the trailers."""
    subject = f"{title} (#{number})"
    check_subject(subject, title_problems(subject, WIDTH))
    raw = body.splitlines()
    lines, _ = scan(raw, 1)
    _, unclosed = fence_flags(raw)
    without_issue, issue = split_issue(
        lines, LINE, OPENED_LINE, ISSUE_KEY, issue_reference
    )
    rest, final = split_trailers(drop_opened(without_issue, LINE, OPENED_LINE), LINE)
    trailers = [line.raw.rstrip() for line in final]
    final_trailers = [*trailers, *([issue] if issue else [])]
    stray = trailer_problems(rest, LINE)
    preamble, blocks, _ = split_blocks(rest)
    sections = [("", preamble), *((block.heading, block.lines) for block in blocks)]
    message = assemble(subject, render_body(sections, SYNTAX), final_trailers)
    _, original, _ = split_blocks(lines)
    fences = [] if unclosed is None else [unclosed + 1]
    record: JSON = {
        "schema": 1,
        "kind": kind,
        "subject": {"line": 1, "text": subject, "conventional": True},
        "first_line": next((line.strip() for line in raw if line.strip()), ""),
        "has_message": bool(message.body),
        "sections": [
            {
                "heading": b.heading,
                "line": b.no,
                "has_content": not all(map(is_blank, b.lines)),
            }
            for b in original
        ],
        "facts": {"unclosed_fences": fences, "stray_trailers": [n for n, _ in stray]},
        "trailers": [
            {"key": key, "value": pr_schema.value_record(value)}
            for key, _, value in (line.partition(":") for line in trailers)
        ],
    }
    try:
        cue = cue_runtime.resolve()
    except cue_runtime.CUEError as exc:
        error = f"merge validation could not run: {exc}"
        raise SystemExit(error) from exc
    refusals = dict(pr_schema.vet(record, cue, "#PRMergeCandidate"))
    if ("facts", "unclosed_fences") in refusals:
        error = (
            f"the PR body is malformed: line {fences[0]}: code fence is never closed"
        )
        raise SystemExit(error)
    check_trailers(refusals, stray, final)
    if final_trailers:
        done = run(
            [find_tool(GIT), "interpret-trailers", "--parse"], stdin=message.text()
        )
        check_round_trip(done.stdout if done.returncode == 0 else "", final_trailers)
    require_final_body(refusals, number)
    return message
