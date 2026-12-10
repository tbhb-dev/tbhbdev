# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Read preflight records for the proposed commit."""

from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from tbhbdev.support import preflight_gate, preflight_policy
from tbhbdev.support.git import git

if TYPE_CHECKING:
    from pathlib import Path


STAGES = "affected-tests gazelle prose lint-baselines"
MISSING = "no preflight result for {sha}: stages without a pass: " + STAGES


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("pass", ""),
        ("absent", MISSING),
        ("other", MISSING),
        ("invalid", MISSING),
        ("base", MISSING),
        ("result", MISSING),
        ("tree", "record for {sha} names a different tree"),
        ("fail", "preflight failed at {sha}: gazelle prose"),
        ("exempt", ""),
        ("unknown", "no preflight result for {sha}"),
    ],
)
def test_problem(pr_checkout: Path, case: str, reason: str) -> None:
    _, base = git("rev-parse", "HEAD")
    source = pr_checkout / "lib/rules/lint/preflight/preflight.py"
    source.parent.mkdir(parents=True)
    source.touch()
    assert git("add", str(source))[0] == 0
    assert git("commit", "-qm", "Add preflight")[0] == 0
    _, head = git("rev-parse", "HEAD")
    _, tree = git("rev-parse", "HEAD^{tree}")
    sha = {"exempt": base, "unknown": "a" * 40}.get(case, head)
    records = pr_checkout / ".git" / "tbhbdev-preflight"
    records.mkdir()
    if case in {"pass", "other", "invalid", "tree", "fail", "base", "result"}:
        if case == "tree":
            tree = "b" * 40
        sample = f"tree {tree}\nbase {base}\nresult pass\n"
        if case == "fail":
            sample = sample.replace("result pass", "result fail gazelle prose")
        elif case == "invalid":
            sample = "result pass\n"
        elif case == "base":
            sample = sample.replace("base ", "")
        elif case == "result":
            sample = sample.replace("pass", "pending")
        (records / (base if case == "other" else sha)).write_text(
            sample, encoding="utf-8"
        )
    expected = reason.format(sha=sha) + "; CI is the full check" if reason else ""
    assert preflight_gate.problem(sha) == expected


def test_problem_reports_git_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    sha = "a" * 40
    monkeypatch.setattr(preflight_gate, "git", Mock(return_value=(0, f".git\n{sha}")))
    probe = Mock(returncode=128, stderr=b"fatal: cannot read object\n")
    monkeypatch.setattr(preflight_gate.subprocess, "run", Mock(return_value=probe))

    assert preflight_gate.problem(sha) == (
        MISSING.format(sha=sha) + "; CI is the full check"
    )


def test_refusal_lists_stages_without_a_pass(pr_checkout: Path) -> None:
    _, base = git("rev-parse", "HEAD")
    source = pr_checkout / "lib/rules/lint/preflight/preflight.py"
    source.parent.mkdir(parents=True)
    source.touch()
    assert git("add", str(source))[0] == 0
    assert git("commit", "-qm", "Add preflight")[0] == 0
    _, head = git("rev-parse", "HEAD")
    records = pr_checkout / ".git" / "tbhbdev-preflight"
    records.mkdir()
    (records / f"{head}.stages").write_text(
        f"base {base} merge-base {base}\ngazelle PASS\nprose PASS\n", encoding="utf-8"
    )

    assert preflight_gate.problem(head) == (
        f"no preflight result for {head}: stages without a pass: "
        "affected-tests lint-baselines; CI is the full check"
    )


def _commit_preflight(root: Path) -> tuple[str, str, Path]:
    _, base = git("rev-parse", "HEAD")
    source = root / "lib/rules/lint/preflight/preflight.py"
    source.parent.mkdir(parents=True)
    source.touch()
    assert git("add", str(source))[0] == 0
    assert git("commit", "-qm", "Add preflight")[0] == 0
    _, head = git("rev-parse", "HEAD")
    records = root / ".git" / "tbhbdev-preflight"
    records.mkdir()
    return base, head, records


def _all_missing(head: str) -> str:
    return MISSING.format(sha=head) + "; CI is the full check"


def test_refusal_lists_all_stages_when_base_advanced(pr_checkout: Path) -> None:
    base, head, records = _commit_preflight(pr_checkout)
    (records / f"{head}.stages").write_text(
        f"base {base} merge-base {base}\ngazelle PASS\nprose PASS\n",
        encoding="utf-8",
    )
    # Advance origin/main without moving its merge base with the head.
    _, tree = git("rev-parse", f"{base}^{{tree}}")
    _, advanced = git("commit-tree", tree, "-p", base, "-m", "Advance")
    assert git("update-ref", "refs/remotes/origin/main", advanced)[0] == 0
    assert git("merge-base", advanced, head) == (0, base)

    assert preflight_gate.problem(head) == _all_missing(head)

    (records / f"{head}.stages").write_text(
        f"base {advanced} merge-base {base}\ngazelle PASS\nprose PASS\n",
        encoding="utf-8",
    )
    assert preflight_gate.problem(head) == (
        f"no preflight result for {head}: stages without a pass: "
        "affected-tests lint-baselines; CI is the full check"
    )


@pytest.mark.parametrize("header", ["mismatch", "malformed", "absent"])
def test_refusal_lists_all_stages_for_unusable_header(
    pr_checkout: Path, header: str
) -> None:
    base, head, records = _commit_preflight(pr_checkout)
    first = {
        "mismatch": f"base {base} merge-base {head}",
        "malformed": f"base {base}",
        "absent": "gazelle PASS",
    }[header]
    (records / f"{head}.stages").write_text(
        f"{first}\ngazelle PASS\nprose PASS\n", encoding="utf-8"
    )

    assert preflight_gate.problem(head) == _all_missing(head)


def test_refusal_lists_all_stages_when_base_is_unresolvable(
    pr_checkout: Path,
) -> None:
    base, head, records = _commit_preflight(pr_checkout)
    (records / f"{head}.stages").write_text(
        f"base {base} merge-base {base}\ngazelle PASS\n", encoding="utf-8"
    )
    assert git("update-ref", "-d", "refs/remotes/origin/main")[0] == 0

    assert preflight_gate.problem(head) == _all_missing(head)


def test_refusal_lists_all_stages_when_base_has_no_merge_base(
    pr_checkout: Path,
) -> None:
    base, head, records = _commit_preflight(pr_checkout)
    _, tree = git("rev-parse", f"{head}^{{tree}}")
    code, unrelated = git("commit-tree", tree, "-m", "Unrelated history")
    assert code == 0
    assert git("update-ref", "refs/remotes/origin/main", unrelated)[0] == 0
    assert git("merge-base", unrelated, head)[0] != 0
    (records / f"{head}.stages").write_text(
        f"base {unrelated} merge-base {base}\ngazelle PASS\nprose PASS\n",
        encoding="utf-8",
    )

    assert preflight_gate.problem(head) == _all_missing(head)


def test_report_when_run_log_is_unwritable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TBHBDEV_RUN_LOG", str(tmp_path))
    preflight_gate.report("a" * 40, "")
    assert capsys.readouterr().err == f"push-gate: pass {'a' * 40}\n"


def test_stage_record_does_not_satisfy_gate(pr_checkout: Path) -> None:
    _, base = git("rev-parse", "HEAD")
    source = pr_checkout / "lib/rules/lint/preflight/preflight.py"
    source.parent.mkdir(parents=True)
    source.touch()
    assert git("add", str(source))[0] == 0
    assert git("commit", "-qm", "Add preflight")[0] == 0
    _, head = git("rev-parse", "HEAD")
    _, tree = git("rev-parse", "HEAD^{tree}")
    records = pr_checkout / ".git" / "tbhbdev-preflight"
    records.mkdir()
    (records / f"{head}.stages").write_text(
        f"base {base} merge-base {base}\ngazelle PASS\n", encoding="utf-8"
    )
    no_result = (
        f"no preflight result for {head}: stages without a pass: "
        "affected-tests prose lint-baselines; CI is the full check"
    )

    assert preflight_gate.problem(head) == no_result

    (records / head).write_text(
        f"tree {tree}\nbase {base}\nresult pass\n", encoding="utf-8"
    )
    assert preflight_gate.problem(head) == ""


@pytest.mark.parametrize("record", ["missing", "fail", "pass"])
def test_check_refuses_without_passing_result(
    pr_checkout: Path,
    record: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, base = git("rev-parse", "HEAD")
    source = pr_checkout / "lib/rules/lint/preflight/preflight.py"
    source.parent.mkdir(parents=True)
    source.touch()
    assert git("add", str(source))[0] == 0
    assert git("commit", "-qm", "Add preflight")[0] == 0
    _, head = git("rev-parse", "HEAD")
    _, tree = git("rev-parse", "HEAD^{tree}")
    records = pr_checkout / ".git" / "tbhbdev-preflight"
    records.mkdir()
    if record != "missing":
        result = "pass" if record == "pass" else "fail pyrefly-cli"
        (records / head).write_text(
            f"tree {tree}\nbase {base}\nresult {result}\n", encoding="utf-8"
        )
    expected = {
        "missing": MISSING.format(sha=head) + "; CI is the full check",
        "fail": f"preflight failed at {head}: pyrefly-cli; CI is the full check",
        "pass": "",
    }[record]

    assert not preflight_gate.REFUSE
    assert preflight_gate.check(head) == ""
    assert (f"push-gate: would refuse {head}" in capsys.readouterr().err) is bool(
        expected
    )
    monkeypatch.setattr(preflight_gate, "REFUSE", True)
    assert preflight_gate.check(head) == expected


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("pass", ""),
        ("incomplete", MISSING),
        ("tree", "record for {sha} names a different tree"),
        ("fail", "preflight failed at {sha}: prose"),
        ("full-fail", "preflight failed at {sha}: actionlint"),
    ],
)
def test_agent_record_gate_decisions(
    pr_checkout: Path, case: str, reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, base = git("rev-parse", "HEAD")
    source = pr_checkout / "lib/rules/lint/preflight/preflight.py"
    source.parent.mkdir(parents=True)
    source.touch()
    assert git("add", str(source))[0] == 0
    assert git("commit", "-qm", "Add preflight")[0] == 0
    _, head = git("rev-parse", "HEAD")
    _, tree = git("rev-parse", "HEAD^{tree}")
    records = pr_checkout / ".git" / "tbhbdev-preflight"
    records.mkdir()
    agent_tree = "b" * 40 if case == "tree" else tree
    agent_body = f"tree {agent_tree}\nbase {base}\nresult pass\n"
    if case == "incomplete":
        agent_body = "result pass\n"
    elif case == "fail":
        agent_body = f"tree {tree}\nbase {base}\nresult fail prose\n"
    (records / f"{head}.agent").write_text(agent_body, encoding="utf-8")
    if case == "full-fail":
        (records / head).write_text(
            f"tree {tree}\nbase {base}\nresult fail actionlint\n", encoding="utf-8"
        )
    expected = reason.format(sha=head) + "; CI is the full check" if reason else ""
    assert preflight_gate.problem(head) == expected
    monkeypatch.setattr(preflight_gate, "REFUSE", True)
    assert preflight_gate.check(head) == expected


def test_required_stages_match_preflight_agent_checks() -> None:
    assert preflight_policy.REQUIRED_STAGES == (
        "affected-tests",
        "gazelle",
        "prose",
        "lint-baselines",
    )
