"""Check the review briefs for regular rounds and merge-only reviews."""

import pytest

from tbhbdev.pr_loop_review_brief import review_brief

HEAD = "abcd1234abcd1234abcd1234abcd1234abcd1234"
PREVIOUS_HEAD = "dcba4321dcba4321dcba4321dcba4321dcba4321"
VERDICT_ENDING = (
    "The very last line of your final answer must be exactly "
    "`VERDICT: GO` or `VERDICT: BLOCK`.\n\n"
)


def test_merge_review_compares_the_approved_and_merged_changes() -> None:
    brief = review_brief("example", 42, HEAD, "main", 3, PREVIOUS_HEAD, PREVIOUS_HEAD)

    assert brief.startswith(
        "# Review example#42 after a merge with main, head abcd1234abcd\n\n"
    )
    assert f"`git diff origin/main...{PREVIOUS_HEAD}`" in brief
    assert f"`git diff origin/main...{HEAD}`" in brief
    assert "The earlier review judged" not in brief
    assert "This is the last round for this PR." not in brief
    assert brief.endswith(VERDICT_ENDING)


@pytest.mark.parametrize(
    ("round_number", "previous_head", "earlier_review", "last_round"),
    [
        (1, PREVIOUS_HEAD, False, False),
        (2, PREVIOUS_HEAD, True, False),
        (2, None, False, False),
        (3, PREVIOUS_HEAD, True, True),
    ],
)
def test_regular_review_round(
    round_number: int,
    previous_head: str | None,
    *,
    earlier_review: bool,
    last_round: bool,
) -> None:
    brief = review_brief(
        "example", 42, HEAD, "stable", round_number, previous_head, None
    )

    assert brief.startswith(
        f"# Review example#42, round {round_number} of 3, head abcd1234abcd\n\n"
    )
    assert f"`git diff origin/stable...{HEAD}`" in brief
    assert ("The earlier review judged" in brief) == earlier_review
    assert (f"`git diff {PREVIOUS_HEAD} {HEAD}`" in brief) == earlier_review
    assert ("This is the last round for this PR." in brief) == last_round
    assert brief.endswith(VERDICT_ENDING)


@pytest.mark.parametrize(
    ("round_number", "previous_head", "merged_from"),
    [(1, None, None), (2, PREVIOUS_HEAD, None), (3, PREVIOUS_HEAD, PREVIOUS_HEAD)],
)
def test_brief_tells_the_reviewer_to_check_and_retry_the_draft(
    round_number: int, previous_head: str | None, merged_from: str | None
) -> None:
    brief = review_brief(
        "example", 42, HEAD, "main", round_number, previous_head, merged_from
    )

    assert "Before your final message, run `tbhbdev review check 42`." in brief
    assert "fix the draft and run the check again, up to 3 tries" in brief
    assert "After 3 failed tries, stop and print the failing check output" in brief


def test_regular_review_brief_routes_debt_to_the_review_report() -> None:
    brief = review_brief("example", 42, HEAD, "main", 1, None, None)

    assert "debt goes in the review report only, never `issue create`." in brief
