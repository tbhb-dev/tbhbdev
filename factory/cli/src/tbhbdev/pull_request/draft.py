# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Validate a draft and retain its title, text, and metadata."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from jsonschema import Draft202012Validator

from tbhbdev.pull_request import frontmatter
from tbhbdev.pull_request.body import (
    Line,
    Problem,
    Section,
    body_problems,
    heading_of,
    is_blank,
    ref_problems,
    scan,
    split_blocks,
)

DRAFT = Path(".github") / "PULL_REQUEST_DRAFT.md"


@dataclass(frozen=True)
class Checked:
    """Everything ``check`` learned. ``rendered`` runs from the title line on."""

    problems: list[Problem]
    title: str = ""
    rendered: list[str] = field(default_factory=list)
    meta: dict[str, object] = field(default_factory=dict)


if TYPE_CHECKING:
    from collections.abc import Sequence

CI_REPORT_MESSAGE = (
    "leave CI and preflight check results out of Verification; "
    "name the committed tests or a runnable command instead"
)
UNCOMMITTED_TEST_MESSAGE = (
    "Verification must cite committed tests in the branch, "
    "not standalone, ad hoc, or uncommitted tests"
)
_CHECK_NAMES = (
    r"(?<![_./-])\b(?:preflight|affected-tests|affected-targets|"
    r"lint-baselines|cli-coverage|gazelle-current|pr-size|design-report)\b(?![_./-])"
)
_RUN_VERBS = r"\b(?:ran|running|executed?|executing)\b"
_RESULT_WORDS = (
    r"\b(?:ran|passed|passing|failed|failing|succeeded|completed?|"
    r"green|pass|fail|ok|results?|reports?)\b"
)
VERIFICATION_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            rf"(?i)(?:"
            rf"{_RUN_VERBS}.*{_CHECK_NAMES}"
            rf"|{_CHECK_NAMES}.*{_RESULT_WORDS}"
            rf"|(?<![_./-])\bpreflight\s+--"
            rf"|//:preflight"
            rf"|bazel(?:isk)?\s+(?:test|build)\s+//\.\.\."
            rf"|(?<![_./-])\bci\b.*\b(?:runs?|running|checks?|checking|"
            rf"reports?|reporting|suite|pass(?:es|ed|ing)?|green|full)\b"
            rf"|\b(?:left|leave)\b.*\bto\s+ci\b(?![_/-])"
            rf")"
        ),
        CI_REPORT_MESSAGE,
    ),
    (
        re.compile(
            r"(?i)(?:"
            r"\bstandalone\s+(?:tests?|checks?|scripts?)\b"
            r"|\bad[- ]hoc\b"
            r"|\buncommitted\b"
            r"|\bnot\s+(?:committed|in\s+(?:the|this)\s+branch)\b"
            r")"
        ),
        UNCOMMITTED_TEST_MESSAGE,
    ),
)


@dataclass(frozen=True)
class DraftHead:
    """The parsed draft, beginning with the H1, and its findings so far."""

    title: str
    lines: list[Line]
    meta: dict[str, object]
    problems: list[Problem]


def check_head(
    text: str, data: object, body: str, schema: dict[str, object]
) -> DraftHead | Checked:
    """Validate frontmatter and locate the draft's title."""
    offset = text.count("\n") - body.count("\n")
    problems = frontmatter.meta_problems(
        data, offset, text, Draft202012Validator(schema)
    )
    meta = data if isinstance(data, dict) and not problems else {}
    lines, scanned = scan(body.splitlines(), offset + 1)
    problems += scanned
    start = next(
        (index for index, line in enumerate(lines) if not is_blank(line)), None
    )
    found = None if start is None else heading_of(lines[start])
    if start is None or found is None or found[0] != 1:
        where = offset + 1 if start is None else lines[start].no
        problems.append(
            (where, "the first line after the frontmatter must be the H1 title")
        )
        return Checked(sorted(problems))
    return DraftHead(found[1], lines[start:], meta, problems)


def verification_problems(lines: Sequence[Line]) -> list[Problem]:
    """Reject CI reports and uncommitted or ad hoc tests in Verification."""
    _, blocks, _ = split_blocks(lines)
    verification = next(
        (block for block in blocks if block.heading == "Verification"), None
    )
    if verification is None:
        return []
    problems: list[Problem] = []
    for line in verification.lines:
        text = line.raw if line.code else line.text
        for pattern, message in VERIFICATION_RULES:
            if pattern.search(text):
                problems.append((line.no, message))
    return problems


def check_body(
    head: DraftHead, sections: Sequence[Section], llm_line: re.Pattern[str]
) -> list[Problem]:
    """Validate the draft's body and references once its title is known."""
    return (
        body_problems(head.lines[1:], head.lines[0], sections, llm_line)
        + ref_problems(head.lines)
        + verification_problems(head.lines[1:])
    )


def checked_draft(head: DraftHead, problems: Sequence[Problem]) -> Checked:
    """Collect the findings from structure checks and the prose tools."""
    return Checked(
        sorted(set(head.problems + list(problems))),
        head.title,
        [line.raw for line in head.lines],
        head.meta,
    )
