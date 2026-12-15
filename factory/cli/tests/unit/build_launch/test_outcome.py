"""Exercise the nightly join of build records and pull request data."""

import json
import stat
lazy from pathlib import Path

import pytest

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
    parsed = [json.loads(line) for line in outcome.lines(rows).splitlines()]
    assert len(parsed) == 2
    assert all(row["version"] == outcome.VERSION for row in parsed)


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
    ledger_file = tmp_path / "ledger.jsonl"
    argv = ["join", "--builds", str(tmp_path / "builds.jsonl")]
    argv += ["--ledger", str(ledger_file)]
    assert ledger.main(argv, "build-ledger") == 0
    assert ledger.read_builds(tmp_path / "builds.jsonl") == []
    assert ledger.read_ledger(ledger_file) == []


def test_start_and_join_create_parent_dirs_mode_0600_and_sibling_locks(
    tmp_path: Path,
) -> None:
    builds = tmp_path / "state" / "builds.jsonl"
    ledger_file = tmp_path / "out" / "ledger.jsonl"
    pulls = tmp_path / "pulls.json"
    pulls.write_text("[]")
    assert (
        ledger.main(
            [
                "start",
                "k#1",
                "r1",
                "--branch",
                "b1",
                "--repo",
                REPO,
                "--builds",
                str(builds),
            ],
            "build-ledger",
        )
        == 0
    )
    assert (
        ledger.main(
            [
                "join",
                "--builds",
                str(builds),
                "--pulls",
                str(pulls),
                "--ledger",
                str(ledger_file),
            ],
            "build-ledger",
        )
        == 0
    )
    assert stat.S_IMODE(builds.stat().st_mode) == 0o600
    assert stat.S_IMODE(ledger_file.stat().st_mode) == 0o600
    assert stat.S_IMODE((builds.parent / ".builds.jsonl.lock").stat().st_mode) == 0o600
    assert (
        stat.S_IMODE((ledger_file.parent / ".ledger.jsonl.lock").stat().st_mode)
        == 0o600
    )
    assert json.loads(builds.read_text().splitlines()[0])["version"] == arm.VERSION
    assert (
        json.loads(ledger_file.read_text().splitlines()[0])["version"]
        == outcome.VERSION
    )


def test_readers_accept_unversioned_and_ignore_unknown_fields(tmp_path: Path) -> None:
    builds = tmp_path / "builds.jsonl"
    builds.write_text(
        json.dumps(
            {
                "issue_key": "k#r1",
                "run": "r1",
                "branch": "b1",
                "repo": REPO,
                "assigned_arm": "sonnet",
                "ran_arm": "sonnet",
                "extra": "ignored",
            }
        )
        + "\n"
    )
    ledger_file = tmp_path / "ledger.jsonl"
    ledger_file.write_text(
        json.dumps(
            {
                "version": 1,
                "run": "r1",
                "issue_key": "k#1",
                "assigned_arm": "sonnet",
                "ran_arm": "sonnet",
                "pr_state": "merged",
                "fix_rounds": 1,
                "review_rounds": 2,
                "block_findings": 0,
                "score": 0.5,
            }
        )
        + "\n"
    )
    assert ledger.read_builds(builds) == [build("r1", "b1")]
    assert ledger.read_ledger(ledger_file) == [
        outcome.Outcome("r1", "k#1", "sonnet", "sonnet", "merged", 1, 2, 0)
    ]


@pytest.mark.parametrize("bad", [2, 0, True, "1"])
def test_readers_reject_unsupported_versions(tmp_path: Path, bad: object) -> None:
    builds = tmp_path / "builds.jsonl"
    builds.write_text(
        json.dumps(
            {
                "version": bad,
                "issue_key": "k#1",
                "run": "r1",
                "branch": "b1",
                "repo": REPO,
                "assigned_arm": "sonnet",
                "ran_arm": "sonnet",
            }
        )
        + "\n"
    )
    with pytest.raises(ValueError, match=f"{bad!r}.*1|{bad}.*1"):
        ledger.read_builds(builds)
    ledger_file = tmp_path / "ledger.jsonl"
    ledger_file.write_text(
        json.dumps(
            {
                "version": 2,
                "run": "r1",
                "issue_key": "k#1",
                "assigned_arm": "sonnet",
                "ran_arm": "sonnet",
                "pr_state": "none",
                "fix_rounds": 0,
                "review_rounds": 0,
                "block_findings": 0,
            }
        )
        + "\n"
    )
    with pytest.raises(ValueError, match=r"2.*1"):
        ledger.read_ledger(ledger_file)


def test_readers_skip_malformed_final_line_and_reject_earlier_corruption(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first_build = build("r1", "b1")
    builds = tmp_path / "builds.jsonl"
    builds.write_text(first_build.to_json() + '\n{"issue_key": "k#2\n')
    assert ledger.read_builds(builds) == [first_build]
    assert str(builds) in capsys.readouterr().err

    builds.write_text('{"issue_key": "bad\n' + first_build.to_json() + "\n")
    with pytest.raises(ValueError, match="Unterminated"):
        ledger.read_builds(builds)

    builds.write_text("[]\n")
    with pytest.raises(TypeError, match="object"):
        ledger.read_builds(builds)

    first_row = outcome.Outcome("r1", "k#1", "sonnet", "sonnet", "none", 0, 0, 0)
    ledger_file = tmp_path / "ledger.jsonl"
    ledger_file.write_text(outcome.lines([first_row]) + '{"run": "r2\n')
    assert ledger.read_ledger(ledger_file) == [first_row]
    assert str(ledger_file) in capsys.readouterr().err
