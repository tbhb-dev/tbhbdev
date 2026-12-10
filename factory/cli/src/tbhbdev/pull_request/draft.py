# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Validate a draft and retain its title, text, and metadata."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from jsonschema import Draft202012Validator

from tbhbdev import cue_runtime
from tbhbdev.content import pull_request as pr_schema
from tbhbdev.pull_request import frontmatter
from tbhbdev.pull_request.body import (
    Block,
    Line,
    Problem,
    Section,
    body_facts,
    count_words,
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
    meta: JSON = field(default_factory=dict)


if TYPE_CHECKING:
    from collections.abc import Sequence

    from tbhbdev.support.json import JSON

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
VERIFICATION_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "verification_reports",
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
        "uncommitted_tests",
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
    meta: JSON
    problems: list[Problem]


def check_head(text: str, data: object, body: str, schema: JSON) -> DraftHead | Checked:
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


def verification_facts(lines: Sequence[Line]) -> dict[str, list[Problem]]:
    """Find CI reports and uncommitted or ad hoc tests in Verification."""
    _, blocks, _ = split_blocks(lines)
    verification = next(
        (block for block in blocks if block.heading == "Verification"), None
    )
    facts: dict[str, list[Problem]] = {name: [] for name, _, _ in VERIFICATION_RULES}
    for line in verification.lines if verification else []:
        text = line.raw if line.code else line.text
        for name, pattern, message in VERIFICATION_RULES:
            if pattern.search(text):
                facts[name].append((line.no, message))
    return facts


def words_of(block: Block) -> int:
    """The prose words of a section."""
    return count_words("\n".join(line.text for line in block.lines))


def section_problem(block: Block, field: str, sections: Sequence[Section]) -> Problem:
    """The finding for a refused field of a section."""
    if field == "heading":
        known = ", ".join(section.heading for section in sections)
        return block.no, f"unknown section '{block.heading}'; use: {known}"
    if field == "has_content":
        return block.no, f"section '{block.heading}' is empty"
    limit = next(s.max_words for s in sections if s.heading == block.heading)
    message = f"section '{block.heading}' has {words_of(block)} words (limit {limit})"
    return block.no, message


def order_problems(
    blocks: Sequence[Block], sections: Sequence[Section]
) -> list[Problem]:
    """Flag each known section that repeats or follows a later one."""
    places = {section.heading: index for index, section in enumerate(sections)}
    problems: list[Problem] = []
    last = -1
    for block in blocks:
        if block.heading in places:
            if places[block.heading] <= last:
                message = f"section '{block.heading}' is duplicated or out of order"
                problems.append((block.no, message))
            last = max(last, places[block.heading])
    return problems


def schema_problems(
    refusals: Sequence[pr_schema.Refusal],
    facts: dict[str, list[Problem]],
    structure: tuple[Sequence[Block], Sequence[Section], int],
) -> list[Problem]:
    """Point each refusal of the schema at the original draft lines."""
    blocks, sections, anchor = structure
    problems: list[Problem] = []
    for path, message in refusals:
        match path:
            case ("title", *_):
                continue  # cog and the title limit are checked from the title
            case ("facts", name, *_):
                problems += facts[name]
            case ("sections", index, field, *_):
                problems.append(section_problem(blocks[int(index)], field, sections))
            case ("_section_order", *_):
                problems += order_problems(blocks, sections)
            case ("_required_sections", heading):
                problems.append((anchor, f"missing required section '{heading}'"))
            case _:
                problems.append((anchor, f"{'.'.join(path)}: {message}"))
    return problems


def check_body(
    head: DraftHead, sections: Sequence[Section], llm_line: re.Pattern[str]
) -> list[Problem]:
    """Validate the draft's body against the schema once its title is known."""
    body = head.lines[1:]
    facts = body_facts(body, llm_line) | verification_facts(body)
    facts["bare_references"] = ref_problems(head.lines)
    _, blocks, _ = split_blocks(body)
    anchor = head.lines[0].no
    record: JSON = {
        "schema": 1,
        "title": {"line": anchor, "text": head.title, "conventional": True},
        "frontmatter": head.meta,
        "policy": [
            {"heading": s.heading, "required": s.required}
            | ({} if s.max_words is None else {"max_words": s.max_words})
            for s in sections
        ],
        "sections": [
            {
                "heading": block.heading,
                "line": block.no,
                "has_content": not all(map(is_blank, block.lines)),
                "words": words_of(block),
            }
            for block in blocks
        ],
        "facts": {name: [no for no, _ in hits] for name, hits in facts.items() if hits},
    }
    try:
        cue = cue_runtime.resolve()
    except cue_runtime.CUEError as exc:
        message = f"pull request validation could not run: {exc}"
        raise SystemExit(message) from exc
    refusals = pr_schema.vet(record, cue)
    return schema_problems(refusals, facts, (blocks, sections, anchor))


def checked_draft(head: DraftHead, problems: Sequence[Problem]) -> Checked:
    """Collect the findings from structure checks and the prose tools."""
    return Checked(
        sorted(set(head.problems + list(problems))),
        head.title,
        [line.raw for line in head.lines],
        head.meta,
    )
