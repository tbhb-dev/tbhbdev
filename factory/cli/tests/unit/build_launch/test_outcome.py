"""Exercise the nightly join of build records and pull request data."""

import json

from tbhbdev.build_launch import arm, outcome

REPO = "o/r"


def build(run: str, branch: str, ran: str = "sonnet") -> arm.Build:
    return arm.Build(f"k#{run}", run, branch, REPO, "sonnet", ran)


def test_a_merged_pull_request_gives_one_row_with_its_counts() -> None:
    pulls = {
        (REPO, "b1"): outcome.Pull(
            "merged", 2, (outcome.Review(("BLOCK", "NIT")), outcome.Review(("BLOCK",)))
        )
    }
    (row,) = outcome.join([build("r1", "b1")], pulls, ())
    assert (row.run, row.pr_state) == ("r1", "merged")
    assert (row.fix_rounds, row.review_rounds, row.block_findings) == (2, 2, 2)


def test_the_row_keeps_both_arms() -> None:
    (row,) = outcome.join([build("r1", "b1", ran="codex")], {}, ())
    assert (row.assigned_arm, row.ran_arm) == ("sonnet", "codex")


def test_a_build_with_no_pull_request_has_a_none_state_and_zero_counts() -> None:
    (row,) = outcome.join([build("r1", "b1")], {}, ())
    assert row.pr_state == "none"
    assert (row.fix_rounds, row.review_rounds, row.block_findings) == (0, 0, 0)


def test_a_later_night_replaces_the_row_of_the_same_build() -> None:
    opened = {(REPO, "b1"): outcome.Pull("open", 0, ())}
    first = outcome.join([build("r1", "b1")], opened, ())
    merged = {(REPO, "b1"): outcome.Pull("merged", 1, (outcome.Review(()),))}
    rows = outcome.join([build("r1", "b1"), build("r2", "b2")], merged, first)
    assert [(r.run, r.pr_state) for r in rows] == [("r1", "merged"), ("r2", "none")]


def test_a_row_of_a_build_no_longer_listed_stays_in_the_ledger() -> None:
    old = outcome.join([build("r0", "b0")], {}, ())
    rows = outcome.join([build("r1", "b1")], {}, old)
    assert [r.run for r in rows] == ["r0", "r1"]


def test_lines_are_one_json_object_per_row() -> None:
    rows = outcome.join([build("r1", "b1"), build("r2", "b2")], {}, ())
    parsed = [json.loads(line) for line in outcome.lines(rows).splitlines()]
    assert len(parsed) == 2
    assert all(row["version"] == outcome.VERSION for row in parsed)
