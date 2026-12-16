"""Test build arm assignment and GitHub pull request outcome fetching."""

import json
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.build_launch import arm, ledger, outcome

if TYPE_CHECKING:
    from collections.abc import Sequence

DATA = Path(__file__).with_name("testdata")
REPO = "tbhb-dev/tbhbdev"
OTHER_REPO = "tbhb-dev/other"


class _FakeTransport:
    def __init__(self, responses: list[object]) -> None:
        self._responses = iter(responses)
        self.calls: list[tuple[str, str, object]] = []

    def request(self, method: str, path: str, payload: object = None) -> object:
        self.calls.append((method, path, payload))
        return next(self._responses)


def _build(branch: str, *, repo: str = REPO, run: str = "run-1") -> arm.Build:
    return arm.Build("k#1", run, branch, repo, "sonnet", "sonnet")


def _commit_node(entry: str | tuple[str, int]) -> dict[str, object]:
    body, parents = entry if isinstance(entry, tuple) else (entry, 1)
    return {"commit": {"messageBody": body, "parents": {"totalCount": parents}}}


type _ReviewEntry = tuple[str, str] | tuple[str, str, str]


@dataclass(frozen=True)
class _GhResult:
    returncode: int
    stdout: str
    stderr: str = ""


def _pr_node(
    state: str,
    commits: list[str | tuple[str, int]],
    reviews: list[_ReviewEntry],
    *,
    author: str = "tbhb-agent",
) -> dict[str, object]:
    review_nodes = [
        {
            "state": entry[0],
            "body": entry[1],
            "author": {
                "login": entry[2] if len(entry) == 3 else "tbhb-dev-agent-reviews"
            },
        }
        for entry in reviews
    ]
    return {
        "state": state,
        "author": {"login": author},
        "commits": {"nodes": [_commit_node(entry) for entry in commits]},
        "reviews": {"nodes": review_nodes},
    }


@pytest.mark.parametrize(
    ("key", "expected"),
    [("o/r#1", "codex"), ("o/r#2", "sonnet"), ("o/r#4", "hydrogen")],
)
def test_assign_prints_the_arm_before_launch(
    key: str, expected: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert ledger.main(["assign", key], "build-ledger") == 0
    assert capsys.readouterr().out == expected + "\n"


def test_fetch_pulls_with_no_builds_skips_github() -> None:
    transport = _FakeTransport([])
    assert ledger.fetch_pulls(transport, []) == {}
    assert transport.calls == []


def test_fetch_pulls_batches_by_repo_and_omits_missing_prs() -> None:
    transport = _FakeTransport(
        [
            {
                "data": {
                    "repository": {
                        "b0": {"nodes": [_pr_node("CLOSED", [], [])]},
                    }
                }
            },
            {
                "data": {
                    "repository": {
                        "b0": {
                            "nodes": [
                                _pr_node("MERGED", ["Generated-by: LLM run=r1"], [])
                            ]
                        },
                        "b1": {"nodes": []},
                    }
                }
            },
        ]
    )
    builds = [
        _build("agent/b2", run="r2"),
        _build("agent/b1", run="r1"),
        _build("agent/b1", run="r1b"),
        _build("agent/b3", repo=OTHER_REPO, run="r3"),
    ]
    pulls = ledger.fetch_pulls(transport, builds)
    assert set(pulls) == {(REPO, "agent/b1"), (OTHER_REPO, "agent/b3")}
    assert pulls[(REPO, "agent/b1")].state == "merged"
    assert pulls[(OTHER_REPO, "agent/b3")].state == "closed"
    assert len(transport.calls) == 2


def test_fetch_pulls_counts_distinct_commit_runs_as_fix_rounds() -> None:
    transport = _FakeTransport(
        [
            {
                "data": {
                    "repository": {
                        "b0": {
                            "nodes": [
                                _pr_node(
                                    "OPEN",
                                    [
                                        "msg\n\nGenerated-by: LLM run=sha-1;x=1",
                                        "msg\n\nGenerated-by: LLM run=sha-1;x=2",
                                    ],
                                    [],
                                )
                            ]
                        },
                        "b1": {
                            "nodes": [
                                _pr_node(
                                    "MERGED",
                                    [
                                        "Generated-by: LLM run=aaa;model=m",
                                        ("Generated-by: LLM run=merge-only;model=m", 2),
                                        "merge main",
                                        ("Generated-by: LLM run=bbb;model=m", 2),
                                        "Generated-by: LLM run=bbb;model=m",
                                        "Generated-by: LLM run=ccc;model=m",
                                    ],
                                    [],
                                )
                            ]
                        },
                        "b2": {"nodes": [_pr_node("OPEN", ["plain commit"], [])]},
                    }
                }
            }
        ]
    )
    builds = [_build("agent/1-one"), _build("agent/2-three"), _build("agent/3-plain")]
    pulls = ledger.fetch_pulls(transport, builds)
    assert pulls[(REPO, "agent/1-one")].fix_rounds == 0
    assert pulls[(REPO, "agent/2-three")].fix_rounds == 2
    assert pulls[(REPO, "agent/3-plain")].fix_rounds == 0


def test_fetch_pulls_parses_submitted_reviews_and_block_findings() -> None:
    review_body = (
        "## Summary\n\n"
        "Mentions P1 and BLOCK in summary prose.\n\n"
        "## Findings\n\n"
        "Inline findings: 3 (P0 security 1, P1 design 1, P2 test 1).\n"
        "F2 to F4.\n\n"
        "- F1: P1 correctness Something broke. Occurs when: x.\n"
        "* F5: P3 docs Minor typo.\n\n"
        "## Suggestions\n\n"
        "- S1: P1 mention in suggestion.\n\n"
        "## Verification\n\n"
        "- Read the diff."
    )
    transport = _FakeTransport(
        [
            {
                "data": {
                    "repository": {
                        "b0": {
                            "nodes": [
                                _pr_node(
                                    "OPEN",
                                    [],
                                    [
                                        ("PENDING", "- F1: P0 security Ignored."),
                                        ("COMMENTED", ""),
                                        ("COMMENTED", "   \n"),
                                        ("CHANGES_REQUESTED", review_body),
                                        ("APPROVED", "## Summary\n\nLooks good."),
                                        (
                                            "COMMENTED",
                                            "## Summary\n\nNon-empty comment review.",
                                        ),
                                    ],
                                )
                            ]
                        }
                    }
                }
            }
        ]
    )
    pulls = ledger.fetch_pulls(transport, [_build("agent/rev")])
    pull = pulls[(REPO, "agent/rev")]
    assert len(pull.reviews) == 3
    assert [r.severities for r in pull.reviews] == [
        ("BLOCK", "BLOCK", "P2", "BLOCK", "P3"),
        (),
        (),
    ]


def test_fetch_pulls_skips_empty_approvals_and_pr_author_reviews() -> None:
    self_reply = "## Findings\n\n- F1: P1 correctness Self reply."
    transport = _FakeTransport(
        [
            {
                "data": {
                    "repository": {
                        "b0": {
                            "nodes": [
                                _pr_node(
                                    "MERGED",
                                    [],
                                    [
                                        ("APPROVED", "", "tbhb-dev-auto-reviews"),
                                        ("APPROVED", "  \n", "tbhb-dev-auto-reviews"),
                                        ("COMMENTED", self_reply, "TBHB-Agent"),
                                        (
                                            "CHANGES_REQUESTED",
                                            "## Findings\n\n- F1: P1 correctness Bug.",
                                        ),
                                    ],
                                    author="tbhb-agent",
                                )
                            ]
                        },
                    }
                }
            }
        ]
    )
    pulls = ledger.fetch_pulls(transport, [_build("agent/a-self-empty")])
    assert [r.severities for r in pulls[(REPO, "agent/a-self-empty")].reviews] == [
        ("BLOCK",)
    ]
    _, _, payload = transport.calls[0]
    query = payload["query"] if isinstance(payload, dict) else ""
    assert "author { login }" in query
    assert "reviews(first: 100) { nodes { state body author { login } } }" in query


def test_fetch_pulls_parses_recorded_github_graphql_response_over_gh() -> None:
    payload = (DATA / "github_pulls.json").read_text(encoding="utf-8")
    calls: list[list[str]] = []

    def gh_stub(argv: Sequence[str]) -> _GhResult:
        calls.append(list(argv))
        return _GhResult(0, payload)

    branches = [
        "agent/tbhbdev-gh2791tb-b71b",
        "agent/tbhbdev-3154-not-planned-bc32",
        "agent/tbhbdev-gh2665tb-ad42",
    ]
    builds = [_build(branch, run=f"run-{i}") for i, branch in enumerate(branches)]
    pulls = ledger.fetch_pulls(gh_stub, builds)
    rows = {row.run: row for row in outcome.join(builds, pulls, ())}
    assert len(calls) == 1
    assert calls[0][:2] == ["api", "graphql"]
    owner, name = REPO.split("/", maxsplit=1)
    for flag in (
        f"owner={owner}",
        f"repo={name}",
        "b0=agent/tbhbdev-3154-not-planned-bc32",
        "b1=agent/tbhbdev-gh2665tb-ad42",
        "b2=agent/tbhbdev-gh2791tb-b71b",
    ):
        assert flag in calls[0]
    got = {
        builds[i].branch: (
            rows[f"run-{i}"].pr_state,
            rows[f"run-{i}"].fix_rounds,
            rows[f"run-{i}"].review_rounds,
            rows[f"run-{i}"].block_findings,
        )
        for i in range(len(builds))
    }
    assert got == {
        "agent/tbhbdev-3154-not-planned-bc32": ("merged", 4, 5, 3),
        "agent/tbhbdev-gh2665tb-ad42": ("merged", 0, 1, 0),
        "agent/tbhbdev-gh2791tb-b71b": ("merged", 1, 2, 1),
    }


def test_fetch_pulls_splits_more_than_25_branches_across_batches() -> None:
    first = {f"b{i}": {"nodes": [_pr_node("OPEN", [], [])]} for i in range(25)}
    second = {"b0": {"nodes": [_pr_node("MERGED", [], [])]}}
    transport = _FakeTransport(
        [
            {"data": {"repository": first}},
            {"data": {"repository": second}},
        ]
    )
    builds = [_build(f"agent/br-{i:02d}") for i in range(26)]
    pulls = ledger.fetch_pulls(transport, builds)
    assert len(transport.calls) == 2
    assert len(pulls) == 26
    assert pulls[(REPO, "agent/br-25")].state == "merged"


def _run_start(builds: Path, issue_key: str, run: str, branch: str) -> int:
    argv = ["start", issue_key, run, "--branch", branch]
    return ledger.main([*argv, "--repo", REPO, "--builds", str(builds)], "build-ledger")


@pytest.mark.parametrize(
    "torn_suffix",
    ['\n{"issue_key": "k#2', '\n{"issue_key": "k#2\n'],
)
def test_start_recovers_from_torn_final_line(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    torn_suffix: str,
) -> None:
    builds = tmp_path / "builds.jsonl"
    first = arm.started("k#1", "r1", "agent/b1", REPO)
    builds.write_text(first.to_json() + torn_suffix, encoding="utf-8")
    assert _run_start(builds, "k#3", "r3", "agent/b3") == 0
    captured = capsys.readouterr()
    assert str(builds) in captured.err
    assert [b.run for b in ledger.read_builds(builds)] == ["r1", "r3"]


def test_start_terminates_unterminated_valid_final_line(tmp_path: Path) -> None:
    builds = tmp_path / "builds.jsonl"
    first = arm.started("k#1", "r1", "agent/b1", REPO)
    builds.write_text(first.to_json(), encoding="utf-8")
    assert _run_start(builds, "k#2", "r2", "agent/b2") == 0
    assert [b.run for b in ledger.read_builds(builds)] == ["r1", "r2"]


def test_start_appends_to_empty_builds_file(tmp_path: Path) -> None:
    builds = tmp_path / "builds.jsonl"
    builds.write_text("", encoding="utf-8")
    assert _run_start(builds, "k#1", "r1", "agent/b1") == 0
    assert [b.run for b in ledger.read_builds(builds)] == ["r1"]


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
    builds.write_text(_build("b1", run="r1").to_json() + "\n")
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
                "issue_key": "k#1",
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
    assert ledger.read_builds(builds) == [_build("b1", run="r1")]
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
    first_build = _build("b1", run="r1")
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
