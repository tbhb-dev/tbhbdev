# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Pure tests for merge message validation."""

import pytest

from tbhbdev.identity.commit.grammar import LINE
from tbhbdev.merge.message import (
    assemble,
    check_round_trip,
    check_subject,
    drop_opened,
    issue_reference,
    split_issue,
    split_trailers,
)
from tbhbdev.pull_request.body import scan
from tbhbdev.pull_request.description import OPENED_LINE
from tbhbdev.testing.builders.merge_examples import ASSIST, GEN, OPENED


def test_a_trailer_git_cannot_read_back_fails() -> None:
    with pytest.raises(SystemExit, match="did not survive"):
        check_round_trip("other\n", [GEN])


def test_assembly_puts_trailers_after_the_rendered_sections() -> None:
    msg = assemble("fix: x (#7)", ["Why\nBecause."], [GEN, ASSIST])
    assert msg.text() == f"fix: x (#7)\n\nWhy\nBecause.\n\n{GEN}\n{ASSIST}\n"
    check_round_trip(f"{GEN}\n{ASSIST}\n", [GEN, ASSIST])


def test_opened_by_is_removed_from_the_final_trailer_block() -> None:
    lines, _ = scan(f"Why.\n\n{GEN}\n{OPENED}\n{ASSIST}\n".splitlines(), 1)
    rest, trailers = split_trailers(drop_opened(lines, LINE, OPENED_LINE), LINE)
    assert [line.text for line in rest] == ["Why.", ""]
    assert [(line.no, line.raw) for line in trailers] == [(3, GEN), (5, ASSIST)]


def test_subject_validation_uses_the_supplied_problems() -> None:
    with pytest.raises(SystemExit, match="too long; invalid type"):
        check_subject("bad", ["too long", "invalid type"])


def test_split_issue_separates_final_issue_before_authorship_scan() -> None:
    body = f"Why.\n\n{OPENED}\n{GEN}\n{ASSIST}\nIssue: owner/repo#42\n"
    lines, _ = scan(body.splitlines(), 1)
    without_issue, issue = split_issue(lines, LINE, OPENED_LINE)
    rest, trailers = split_trailers(drop_opened(without_issue, LINE, OPENED_LINE), LINE)
    assert issue == "Issue: owner/repo#42"
    assert [line.text for line in rest] == ["Why.", ""]
    assert [(line.no, line.raw) for line in trailers] == [(4, GEN), (5, ASSIST)]


def test_split_issue_ignores_fenced_code_and_middle_lines() -> None:
    fenced, _ = scan("Why.\n\n```\nIssue: owner/repo#42\n```\n".splitlines(), 1)
    rest, issue = split_issue(fenced, LINE, OPENED_LINE)
    assert issue is None
    assert len(rest) == len(fenced)

    prose, _ = scan("Why.\nIssue: owner/repo#42\n".splitlines(), 1)
    rest, issue = split_issue(prose, LINE, OPENED_LINE)
    assert issue is None
    assert len(rest) == len(prose)

    only_issue, _ = scan("Issue: owner/repo#42\n".splitlines(), 1)
    rest, issue = split_issue(only_issue, LINE, OPENED_LINE)
    assert issue == "Issue: owner/repo#42"
    assert rest == []


def test_split_issue_refuses_invalid_or_duplicate_issue_lines() -> None:
    bad, _ = scan(f"Why.\n\n{GEN}\nIssue: #42\n".splitlines(), 1)
    with pytest.raises(SystemExit, match="invalid Issue trailer"):
        split_issue(bad, LINE, OPENED_LINE)

    dup, _ = scan("Why.\n\nIssue: owner/repo#1\nIssue: owner/repo#2\n".splitlines(), 1)
    with pytest.raises(SystemExit, match="only one Issue"):
        split_issue(dup, LINE, OPENED_LINE)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Issue: owner/repo#42", "owner/repo#42"),
        ("Issue: Owner/repo.name#1", "Owner/repo.name#1"),
        ("Issue: #42", None),
        ("Issue: owner/repo#0", None),
        ("Issue: owner/..#42", None),
        ("Issue: owner/repo#42 extra", None),
        ("Issue:owner/repo#42", None),
        ("Not-Issue: owner/repo#42", None),
    ],
)
def test_issue_reference_parses_valid_issue_lines(
    line: str, expected: str | None
) -> None:
    assert issue_reference(line) == expected
