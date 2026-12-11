"""Check updates to a build's starting branch and preflight records."""

import io
import sys
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from tbhbdev.guard import pre_push_guard as pg
from tbhbdev.guard import push_rules as rule_names

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

DELETION = (
    "deletion refused; this run may only update its start ref or create its split ref"
)


@pytest.mark.parametrize(
    "case",
    [
        ("fix/topic", "ba", 0, ""),
        ("agent/example", "ba", 0, "this run may only push refs/heads/fix/topic"),
        (
            "fix/topic",
            "0a",
            0,
            DELETION,
        ),
        ("fix/topic", "b0", 0, "the start ref must already exist; push refused"),
        ("fix/topic", "ba", 1, ""),
        (
            "fix/topic",
            "ba",
            128,
            "git merge-base could not check ancestry; push refused",
        ),
        # The advertised tip c is an ancestor of the fetched start a and the fix b.
        ("fix/topic", "bc", 0, "remote tip changed since fetch; push refused"),
    ],
)
def test_start_ref_push(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: tuple[str, str, int, str]
) -> None:
    branch, shas, ancestry, expected = case
    monkeypatch.setenv(pg.RUN_START_REF_ENV, "refs/heads/fix/topic")
    monkeypatch.setenv(pg.RUN_START_TIP_ENV, "a" * 40)
    monkeypatch.setattr(pg.preflight_gate, "check", Mock(return_value=""))
    for name in ("remote_tips", "known_objects", "agent_commit_problems"):
        monkeypatch.setattr(pg, name, Mock(return_value=[]))
    git = Mock(side_effect=[(0, str(tmp_path)), (ancestry, ""), (0, "a" * 40)])
    monkeypatch.setattr(pg, "git", git)
    local, old = shas
    ref = f"refs/heads/{branch}"
    problems = pg.push_problems(
        "origin",
        [f"HEAD {local * 40} {ref} {old * 40}"],
        agent_push=True,
        run_name="example",
    )
    assert problems == ([f"{ref}: {expected}"] if expected else [])
    if ancestry:
        git.assert_called_with(
            *pg.SAFE,
            "rev-parse",
            "--verify",
            "--quiet",
            "refs/remotes/origin/fetched/heads/fix/topic^{commit}",
        )


@pytest.fixture
def push(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., list[pg.Refusal]]:
    """Push ``local`` over ``old``; the launch pin is a and git dir is tmp_path."""
    monkeypatch.setenv(pg.RUN_START_REF_ENV, "refs/heads/fix/topic")
    monkeypatch.setenv(pg.RUN_START_TIP_ENV, "a" * 40)
    monkeypatch.setattr(pg.preflight_gate, "check", Mock(return_value=""))
    for name in ("remote_tips", "known_objects", "agent_commit_problems"):
        monkeypatch.setattr(pg, name, Mock(return_value=[]))
    monkeypatch.setattr(pg, "git", Mock(return_value=(0, str(tmp_path))))

    def run(local: str, old: str, branch: str = "fix/topic") -> list[pg.Refusal]:
        row = f"HEAD {local * 40} refs/heads/{branch} {old * 40}"
        return pg.push_problems("origin", [row], agent_push=True, run_name="example")

    return run


REFUSED = ["refs/heads/fix/topic: remote tip changed since fetch; push refused"]


def test_second_push_after_an_own_push_is_accepted(
    tmp_path: Path, push: Callable[..., list[pg.Refusal]]
) -> None:
    assert push("b", "a") == []
    assert push("c", "b") == []
    recorded = (tmp_path / pg.PUSHED_TIPS_FILE).read_text("utf-8")
    assert recorded == f"{'b' * 40}\n{'c' * 40}\n"


def test_tip_moved_by_someone_else_is_refused(
    tmp_path: Path, push: Callable[..., list[pg.Refusal]]
) -> None:
    assert push("b", "a") == []
    assert push("c", "d") == REFUSED
    assert (tmp_path / pg.PUSHED_TIPS_FILE).read_text("utf-8") == "b" * 40 + "\n"


def test_push_that_fails_after_the_guard_keeps_the_launch_pin(
    push: Callable[..., list[pg.Refusal]],
) -> None:
    assert push("b", "a") == []  # recorded, but the push never landed
    assert push("c", "a") == []  # the remote still shows the pin


def test_start_ref_push_without_a_git_directory_is_refused(
    monkeypatch: pytest.MonkeyPatch, push: Callable[..., list[pg.Refusal]]
) -> None:
    monkeypatch.setattr(pg, "git", Mock(return_value=(128, "")))
    assert push("b", "a") == [
        "refs/heads/fix/topic: cannot find the git directory; push refused"
    ]


def test_recorded_tip_is_not_accepted_for_another_ref(
    tmp_path: Path, push: Callable[..., list[pg.Refusal]]
) -> None:
    assert push("b", "a") == []
    problems = push("c", "b", "agent/example")
    assert problems == [
        "refs/heads/agent/example: this run may only push refs/heads/fix/topic"
    ]
    row = ("c" * 40, "refs/heads/agent/example", "b" * 40)
    assert pg.ref_problems("origin", row, [], pg.SigningKeys(), None) == []
    assert (tmp_path / pg.PUSHED_TIPS_FILE).read_text("utf-8") == "b" * 40 + "\n"


SPLIT = "agent/example-split"


def test_start_ref_run_creates_the_split_ref_once(
    push: Callable[..., list[pg.Refusal]],
) -> None:
    assert push("b", "0", SPLIT) == []


@pytest.mark.parametrize(
    "case",
    [
        ("b", "c", SPLIT, "the split ref may only be created once; push refused"),
        ("0", "c", SPLIT, DELETION),
        ("b", "0", "agent/other", "this run may only push refs/heads/fix/topic"),
        ("b", "0", "agent/example", "this run may only push refs/heads/fix/topic"),
    ],
)
def test_split_ref_refusals(
    push: Callable[..., list[pg.Refusal]], case: tuple[str, str, str, str]
) -> None:
    local, old, branch, expected = case
    assert push(local, old, branch) == [f"refs/heads/{branch}: {expected}"]


def test_run_without_a_start_ref_cannot_push_a_split_ref() -> None:
    problem = pg.destination_problem(
        f"refs/heads/{SPLIT}",
        deleting=False,
        agent_push=True,
        run_name="example",
        start_ref=None,
    )
    assert problem == (
        f"refs/heads/{SPLIT}: this run may only push refs/heads/agent/example"
    )


@pytest.mark.parametrize("ref", ["refs/heads/main", "refs/heads/master"])
def test_protected_branch_cannot_be_updated_as_start_ref(ref: str) -> None:
    problem = pg.destination_problem(
        ref, deleting=False, agent_push=True, run_name="example", start_ref=ref
    )
    assert problem is not None
    assert "push to a protected branch refused" in problem


@pytest.mark.parametrize(
    "case",
    [
        (True, False, None, "would refuse"),
        (True, True, False, "pass"),
        (True, False, True, "refused"),
        (False, False, False, ""),
    ],
)
def test_push_preflight_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[bool, bool, bool | None, str],
) -> None:
    agent, recorded, refuse, label = case
    base, pushed, tree = "a" * 40, "b" * 40, "c" * 40
    monkeypatch.setattr(pg, "remote_tips", Mock(return_value=[]))
    monkeypatch.setattr(pg, "ref_problems", Mock(return_value=[]))
    rev_parse = Mock(return_value=(0, f"{tmp_path}\n{tree}"))
    monkeypatch.setattr(pg.preflight_gate, "git", rev_parse)
    monkeypatch.setattr(
        pg.preflight_gate.subprocess, "run", Mock(return_value=Mock(returncode=0))
    )
    if recorded:
        records = tmp_path / "tbhbdev-preflight"
        records.mkdir()
        (records / pushed).write_text(
            f"tree {tree}\nbase {base}\nresult pass\n", encoding="utf-8"
        )
    log = tmp_path / "run.log"
    monkeypatch.setenv("TBHBDEV_RUN_LOG", str(log))
    monkeypatch.setenv(pg.RUN_NAME_ENV, "example")
    monkeypatch.delenv(pg.RUN_START_REF_ENV, raising=False)
    monkeypatch.setattr(pg, "agent_operation", Mock(return_value=agent))
    monkeypatch.setattr(pg, "session_root", Mock(return_value=None))
    if refuse is not None:
        monkeypatch.setattr(pg.preflight_gate, "REFUSE", refuse)
    row = f"HEAD^ {pushed} refs/heads/agent/example {base}\n"
    monkeypatch.setattr(sys, "stdin", io.StringIO(row))

    status = pg.main(["origin", "https://github.com/tbhb-dev/tbhbdev.git"], "guard")
    assert status == int(bool(refuse))
    err = capsys.readouterr().err
    if label:
        assert rev_parse.call_args.args[-1] == f"{pushed}^{{tree}}"
        assert err.startswith(f"push-gate: {label} {pushed}")
        refused = f"refusal: pre-push: {err.splitlines()[1]}\n" if refuse else ""
        assert log.read_text(encoding="utf-8") == err.splitlines()[0] + "\n" + refused
        assert ("CI is the full check" in err) is not recorded
    else:
        rev_parse.assert_not_called()
        assert err == ""
        assert not log.exists()


def rules(problems: list[pg.Refusal]) -> list[str]:
    return [problem.rule for problem in problems]


@pytest.mark.parametrize(
    "case",
    [
        ("b", "c", SPLIT, rule_names.SPLIT_ONCE),
        ("0", "c", SPLIT, rule_names.RUN_DELETION),
        ("b", "0", "agent/other", rule_names.RUN_BRANCH),
        ("b", "0", "fix/topic", rule_names.START_REF_MISSING),
        ("c", "d", "fix/topic", rule_names.TIP_CHANGED),
    ],
)
def test_each_push_problem_names_its_rule(
    push: Callable[..., list[pg.Refusal]], case: tuple[str, str, str, str]
) -> None:
    local, old, branch, rule = case
    assert rules(push(local, old, branch)) == [rule]


def test_a_missing_git_directory_names_its_rule(
    monkeypatch: pytest.MonkeyPatch, push: Callable[..., list[pg.Refusal]]
) -> None:
    monkeypatch.setattr(pg, "git", Mock(return_value=(128, "")))
    assert rules(push("b", "a")) == [rule_names.GIT_DIR]


@pytest.mark.parametrize(
    "case",
    [
        ("refs/heads/main", False, "", None, rule_names.PROTECTED),
        ("refs/heads/fix/x", False, "", None, rule_names.AGENT_BRANCH),
        ("refs/heads/fix/x", True, "", None, rule_names.AGENT_DELETION),
    ],
)
def test_each_destination_problem_names_its_rule(
    case: tuple[str, bool, str, str | None, str],
) -> None:
    ref, deleting, run_name, start_ref, rule = case
    problem = pg.destination_problem(
        ref,
        deleting=deleting,
        agent_push=True,
        run_name=run_name,
        start_ref=start_ref,
    )
    assert problem is not None
    assert problem.rule == rule


def test_a_destination_that_is_allowed_has_no_problem() -> None:
    assert (
        pg.destination_problem(
            "refs/heads/agent/x",
            deleting=False,
            agent_push=True,
            run_name="",
            start_ref=None,
        )
        is None
    )


def test_a_failed_preflight_names_its_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pg.preflight_gate, "check", Mock(return_value="no result"))
    rows = [("b" * 40, "refs/heads/agent/x", "0" * 40)]
    problems = pg.preflight_problems(rows, agent_push=True)
    assert rules(problems) == [rule_names.PREFLIGHT]
    assert problems == ["refs/heads/agent/x: no result"]


def test_a_human_push_without_a_record_is_not_refused() -> None:
    rows = [("b" * 40, "refs/heads/fix/x", "0" * 40)]
    assert pg.preflight_problems(rows, agent_push=False) == []


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    """The refusal records ``main`` sends, as (rule, tool)."""
    records: list[tuple[str, str, str]] = []

    def stub(rule: str, tool: str, hook: str) -> None:
        records.append((rule, tool, hook))

    monkeypatch.setattr(pg, "send_refusal", stub)
    return records


def test_main_sends_one_refusal_line_per_problem(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    sent: list[tuple[str, str, str]],
) -> None:
    monkeypatch.setattr(
        pg,
        "inspect_push",
        Mock(
            return_value=[
                pg.Refusal(rule_names.PROTECTED, "first"),
                pg.Refusal(rule_names.TIP_CHANGED, "second"),
            ]
        ),
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    for variable in ("SKIP", "PREK_SKIP"):
        monkeypatch.delenv(variable, raising=False)
    assert pg.main(["origin", "url"], "guard") == 1
    assert capsys.readouterr().err == "first\nsecond\n"
    assert sent == [
        (rule_names.PROTECTED, pg.TOOL, "pre-push-guard"),
        (rule_names.TIP_CHANGED, pg.TOOL, "pre-push-guard"),
    ]


def test_main_names_a_failed_inspection(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    sent: list[tuple[str, str, str]],
) -> None:
    monkeypatch.setattr(pg, "inspect_push", Mock(side_effect=pg.InspectionError("bad")))
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    for variable in ("SKIP", "PREK_SKIP"):
        monkeypatch.delenv(variable, raising=False)
    assert pg.main(["origin", "url"], "guard") == 1
    assert capsys.readouterr().err == "pre-push-guard: bad; push refused\n"
    assert sent == [(rule_names.INSPECTION, pg.TOOL, "pre-push-guard")]


@pytest.mark.usefixtures("sent")
@pytest.mark.parametrize("skipped", [False, True])
def test_main_appends_each_refusal_to_the_run_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, skipped: bool
) -> None:
    log = tmp_path / "run.log"
    monkeypatch.setenv("TBHBDEV_RUN_LOG", str(log))
    refusals = [
        pg.Refusal(rule_names.PROTECTED, "first\nmore"),
        pg.Refusal(rule_names.TIP_CHANGED, "second"),
    ]
    monkeypatch.setattr(pg, "inspect_push", Mock(return_value=refusals))
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    monkeypatch.delenv("PREK_SKIP", raising=False)
    if skipped:
        monkeypatch.setenv("SKIP", "1")
    else:
        monkeypatch.delenv("SKIP", raising=False)

    assert pg.main(["origin", "url"], "guard") == 1
    expected = (
        ["refusal: pre-push: pre-push-guard: SKIP is set; push refused"]
        if skipped
        else ["refusal: pre-push: first", "refusal: pre-push: second"]
    )
    assert log.read_text(encoding="utf-8").splitlines() == expected
