# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for pull request description."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tbhbdev.identity.commit.grammar import check_message
from tbhbdev.identity.trailers import (
    format_value,
    identity_key,
    merge_pr_trailers,
)
from tbhbdev.pull_request import body as pr_body
from tbhbdev.pull_request import description as pr_description
from tbhbdev.pull_request import draft as pr_draft
from tbhbdev.testing.builders.pr_draft_samples import (
    BASE,
    FALLBACK,
    GEN,
    OTHER,
    SESSION,
    SUBAGENT,
    structure,
)


def value(**attrs: str) -> str:
    return format_value(attrs)


def test_merge_dedupes_and_orders() -> None:
    a = value(harness="claude-code", model="a:m1")
    b = value(harness="codex", model="a:m2")
    found = [("Assisted-by", a), ("Generated-by", b), ("Assisted-by", a)]
    assert merge_pr_trailers(found, None) == [("Generated-by", b), ("Assisted-by", a)]


def test_generated_by_wins_whichever_comes_first() -> None:
    low = value(effort="low", harness="claude-code", model="a:m")
    high = value(effort="high", harness="claude-code", model="a:m")
    assert merge_pr_trailers([("Assisted-by", low), ("Generated-by", high)], None) == [
        ("Generated-by", high)
    ]
    assert merge_pr_trailers([("Generated-by", high), ("Assisted-by", low)], None) == [
        ("Generated-by", high)
    ]
    assert merge_pr_trailers([("Generated-by", high), ("Generated-by", low)], None) == [
        ("Generated-by", high)
    ]
    assert merge_pr_trailers([("Assisted-by", high), ("Assisted-by", low)], None) == [
        ("Assisted-by", high)
    ]


def test_posting_agent_is_added_as_assisted_once() -> None:
    a = value(harness="claude-code", model="a:m")
    me = value(harness="codex", model="o:m")
    assert merge_pr_trailers([("Generated-by", a)], me) == [
        ("Generated-by", a),
        ("Assisted-by", me),
    ]
    assert merge_pr_trailers([], me) == [("Assisted-by", me)]
    assert merge_pr_trailers([("Generated-by", me)], me) == [("Generated-by", me)]
    assert merge_pr_trailers([("Assisted-by", me)], me) == [("Assisted-by", me)]
    assert merge_pr_trailers([], None) == []


def identity(harness: str, model: str, session: str) -> str:
    extra = {"session": session} if session else {}
    return value(harness=harness, model=model, **extra)


IDENTITIES = st.builds(
    identity,
    st.sampled_from(["claude-code", "codex"]),
    st.sampled_from(["a:m1", "a:m2"]),
    st.sampled_from(["", SESSION, SUBAGENT]),
)


TRAILERS = st.lists(
    st.tuples(st.sampled_from(["Generated-by", "Assisted-by"]), IDENTITIES)
)


@given(TRAILERS, st.none() | IDENTITIES)
def test_merge_properties(found: list[tuple[str, str]], posting: str | None) -> None:
    merged = merge_pr_trailers(found, posting)
    keys = [identity_key(v) for _, v in merged]
    assert len(keys) == len(set(keys))
    wanted = {identity_key(v) for _, v in found}
    if posting is not None:
        wanted.add(identity_key(posting))
    assert set(keys) == wanted
    roles = [k for k, _ in merged]
    assert roles == sorted(roles, key=lambda role: role != "Generated-by")
    generated = {identity_key(v) for k, v in found if k == "Generated-by"}
    for (role, _), key in zip(merged, keys, strict=True):
        assert (role == "Generated-by") == (key in generated)
    assert not check_message("\n".join(f"{k}: {v}" for k, v in merged))


def test_body_of_keeps_spaces_and_edge_letters() -> None:
    assert pr_description.body_of(["# T", "", "## Why", "x  ", ""]) == "## Why\nx  \n"
    assert pr_description.body_of(["# T", "", "Xylophone X", ""]) == "Xylophone X\n"
    assert pr_description.body_of(["# T", "## Why", "x"]) == "## Why\nx\n"


def test_same_identity_in_commit_and_posting_is_one_generated_by() -> None:
    """Generated-by wins over the posting agent's own Assisted-by."""
    assert merge_pr_trailers([("Generated-by", FALLBACK)], FALLBACK) == [
        ("Generated-by", FALLBACK)
    ]


def test_generated_by_precedes_assisted_by() -> None:
    assert merge_pr_trailers([("Assisted-by", OTHER), ("Generated-by", GEN)], None) == [
        ("Generated-by", GEN),
        ("Assisted-by", OTHER),
    ]


def test_an_opened_by_line_does_not_hide_later_trailers() -> None:
    assert structure(BASE + "\nOpened-by: x\nGenerated-by: LLM x\n") == [
        (15, pr_body.OPENED_MESSAGE),
        (16, "the script writes Generated-by and Assisted-by; remove this line"),
    ]


def test_description_refuses_a_trailer_that_fails_the_grammar() -> None:
    checked = pr_draft.Checked([], rendered=["# T", "", "## Why", "x"])
    with pytest.raises(
        SystemExit, match=r"^invalid LLM trailer: LLM model=a:m: harness required$"
    ):
        pr_description.description(checked, None, [("Generated-by", "LLM model=a:m")])


def test_description_appends_the_merged_trailers() -> None:
    checked = pr_draft.Checked([], rendered=["# T", "", "## Why", "x"])
    got = pr_description.description(checked, GEN, [], "Opened-by: o")
    assert got == "## Why\nx\n\nOpened-by: o\n"


@pytest.mark.parametrize(
    ("body", "kept"),
    [
        ("## Why\n\nx\n\nIssue note `Issues/a/b.md`\n\nOpened-by: o\n", True),
        ("Issue note `Issues/a/b.md`\n", True),
        ("## Why\n\nsee Issue note `Issues/a/b.md` here\n", False),
        ("Issue note Issues/a/b.md\n", False),
        ("", False),
    ],
)
def test_note_line_finds_a_line_of_its_own(body: str, kept: bool) -> None:
    found = pr_description.note_line(body)
    assert found == ("Issue note `Issues/a/b.md`" if kept else None)


SONNET = value(harness="claude-code", model="anthropic:claude-sonnet-5-5")
GEMINI = value(harness="antigravity", model="google:gemini-3")
CODEX = value(harness="codex", model="openai:gpt-6.1-sol")


def part_of(body: str, line: str) -> str:
    """The ``part=`` attribute of the body line that starts with ``line``."""
    (found,) = [row for row in body.splitlines() if row.startswith(line)]
    return found.split("part=")[1].split(";")[0].split()[0]


def test_each_line_of_a_three_session_body_shows_its_part() -> None:
    checked = pr_draft.Checked([], rendered=["# T", "", "## Why", "x"])
    found = [("Generated-by", SONNET), ("Generated-by", GEMINI)]
    runs = {identity_key(GEMINI): "review-fix", identity_key(CODEX): "refinement"}
    got = pr_description.description(checked, CODEX, found, None, runs)
    assert part_of(got, "Generated-by: " + SONNET[:30]) == "build"
    assert part_of(got, "Generated-by: " + GEMINI[:30]) == "review-fix"
    assert part_of(got, "Assisted-by: ") == "refinement"


def test_a_posting_session_without_a_commit_or_run_adds_no_line() -> None:
    checked = pr_draft.Checked([], rendered=["# T", "", "## Why", "x"])
    got = pr_description.description(checked, CODEX, [("Generated-by", SONNET)])
    assert "codex" not in got
    assert got.count("Generated-by") == 1
    assert pr_description.description(checked, CODEX, []) == "## Why\nx\n"


@pytest.mark.parametrize("part", pr_description.PARTS)
def test_the_four_parts_are_accepted(part: str) -> None:
    checked = pr_draft.Checked([], rendered=["# T", "", "## Why", "x"])
    runs = {identity_key(SONNET): part}
    got = pr_description.description(
        checked, None, [("Generated-by", SONNET)], None, runs
    )
    assert part_of(got, "Generated-by") == part


def test_the_check_refuses_a_line_that_matches_no_commit_or_run() -> None:
    line = f"Generated-by: {pr_description.with_part(CODEX, 'build')}"
    known = {identity_key(SONNET)}
    with pytest.raises(SystemExit, match="matches no commit or recorded run"):
        pr_description.check_body(line + "\n", known)
    pr_description.check_body(line + "\n", known | {identity_key(CODEX)})


def test_the_check_refuses_a_line_without_a_valid_part() -> None:
    known = {identity_key(SONNET)}
    with pytest.raises(SystemExit, match="part"):
        pr_description.check_body(f"Generated-by: {SONNET}\n", known)
    bad = pr_description.with_part(SONNET, "draft")
    with pytest.raises(SystemExit, match="part"):
        pr_description.check_body(f"Assisted-by: {bad}\n", known)
