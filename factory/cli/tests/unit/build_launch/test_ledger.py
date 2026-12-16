"""Test build arm assignment and GitHub pull request outcome fetching."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.build_launch import arm, ledger

if TYPE_CHECKING:
    from pathlib import Path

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


type _ReviewEntry = tuple[str, str] | tuple[str, str, str | None]


def _author(login: str | None) -> dict[str, str] | None:
    return {"login": login} if login is not None else None


def _pr_node(
    state: str,
    commits: list[str | tuple[str, int]],
    reviews: list[_ReviewEntry],
    *,
    author: str | None = "tbhb-agent",
) -> dict[str, object]:
    review_nodes = [
        {
            "state": entry[0],
            "body": entry[1],
            "author": _author(
                entry[2] if len(entry) == 3 else "tbhb-dev-agent-reviews"
            ),
        }
        for entry in reviews
    ]
    return {
        "state": state,
        "author": _author(author),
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
                                            "APPROVED",
                                            "## Summary\n\nGhost reviewer.",
                                            None,
                                        ),
                                    ],
                                    author="tbhb-agent",
                                )
                            ]
                        },
                        "b1": {
                            "nodes": [
                                _pr_node(
                                    "OPEN",
                                    [],
                                    [
                                        (
                                            "CHANGES_REQUESTED",
                                            "## Findings\n\n- F1: P1 correctness Bug.",
                                        )
                                    ],
                                    author=None,
                                )
                            ]
                        },
                    }
                }
            }
        ]
    )
    pulls = ledger.fetch_pulls(
        transport, [_build("agent/a-self-empty"), _build("agent/b-ghost-pr")]
    )
    assert [r.severities for r in pulls[(REPO, "agent/a-self-empty")].reviews] == [()]
    assert [r.severities for r in pulls[(REPO, "agent/b-ghost-pr")].reviews] == [
        ("BLOCK",)
    ]
    _, _, payload = transport.calls[0]
    query = payload["query"] if isinstance(payload, dict) else ""
    assert "author { login }" in query
    assert "reviews(first: 100) { nodes { state body author { login } } }" in query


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
