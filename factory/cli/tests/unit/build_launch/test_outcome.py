"""Exercise the nightly join of build records and pull request data."""

import json
lazy from pathlib import Path

lazy import pytest

from tbhbdev.build_launch import arm, ledger, outcome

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
    assert len(outcome.lines(rows).splitlines()) == 2


def test_start_records_the_build_and_prints_its_arm(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    builds = tmp_path / "builds.jsonl"
    argv = ["start", "k#1", "r1", "--branch", "b1", "--repo", REPO]
    assert ledger.main([*argv, "--builds", str(builds)], "build-ledger") == 0
    assert ledger.main([*argv, "--builds", str(builds), "--ran", "codex"], "p") == 0
    first, second = ledger.read_builds(builds)
    assert capsys.readouterr().out.split() == [first.ran_arm, "codex"]
    assert first.assigned_arm == first.ran_arm == arm.assign("k#1")
    assert (second.assigned_arm, second.ran_arm) == (first.assigned_arm, "codex")


def test_join_writes_one_ledger_row_per_build_and_updates_it_the_next_night(
    tmp_path: Path,
) -> None:
    builds = tmp_path / "builds.jsonl"
    builds.write_text(build("r1", "b1").to_json() + "\n")
    pulls = tmp_path / "pulls.json"
    ledger_file = tmp_path / "ledger.jsonl"
    argv = ["join", "--builds", str(builds), "--ledger", str(ledger_file)]
    pulls.write_text("[]")
    assert ledger.main([*argv, "--pulls", str(pulls)], "build-ledger") == 0
    (row,) = ledger.read_ledger(ledger_file)
    assert row.pr_state == "none"
    pull = {"repo": REPO, "branch": "b1", "state": "merged", "fix_rounds": 1}
    pulls.write_text(json.dumps([{**pull, "reviews": [["BLOCK", "NIT"]]}]))
    assert ledger.main([*argv, "--pulls", str(pulls)], "build-ledger") == 0
    (row,) = ledger.read_ledger(ledger_file)
    assert (row.pr_state, row.fix_rounds, row.block_findings) == ("merged", 1, 1)


def test_join_before_the_first_build_writes_an_empty_ledger(tmp_path: Path) -> None:
    pulls = tmp_path / "pulls.json"
    pulls.write_text("[]")
    ledger_file = tmp_path / "ledger.jsonl"
    argv = ["join", "--builds", str(tmp_path / "builds.jsonl")]
    argv += ["--pulls", str(pulls), "--ledger", str(ledger_file)]
    assert ledger.main(argv, "build-ledger") == 0
    assert ledger.read_builds(tmp_path / "builds.jsonl") == []
    assert ledger.read_ledger(ledger_file) == []
