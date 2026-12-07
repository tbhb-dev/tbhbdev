"""Exercise the PR loop from observed and recorded state."""

from dataclasses import replace
from typing import Literal

import pytest

from tbhbdev.merge import loop_decide as loop

HEAD = "abcd1234abcd1234"
OLD_HEAD = "dcba4321dcba4321"
GREEN = loop.Observed(
    state="OPEN",
    head=HEAD,
    is_draft=False,
    mergeable="MERGEABLE",
    review_decision="",
    ci=("COMPLETED", "SUCCESS"),
    ci_triage=None,
    approved_at_head=False,
    fix_run_out=False,
    merge_main_run_out=False,
    review_run=None,
    gate_refusal=None,
)
START = loop.Recorded(
    rounds=0,
    extra_rounds=0,
    review_head=None,
    judged_head=None,
    held=False,
    rereview=False,
    merge_main_head=None,
)


@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_closed_pr_is_done(state: Literal["MERGED", "CLOSED"]) -> None:
    observed = replace(GREEN, state=state, fix_run_out=True)
    assert loop.decide(observed, START) == loop.Step(
        "done",
        None,
        "abcd1234 PR merged" if state == "MERGED" else "abcd1234 PR closed",
    )


@pytest.mark.parametrize(
    ("fix_run_out", "merge_main_run_out"), [(True, False), (False, True)]
)
def test_outstanding_run_waits_before_conflicts(
    *, fix_run_out: bool, merge_main_run_out: bool
) -> None:
    observed = replace(
        GREEN,
        mergeable="CONFLICTING",
        fix_run_out=fix_run_out,
        merge_main_run_out=merge_main_run_out,
    )
    step = loop.decide(observed, START)
    assert step.kind == "wait"
    assert step.action is None


@pytest.mark.parametrize("merge_main_head", [None, OLD_HEAD, HEAD])
def test_conflict_attempts_merge_main_once_per_head(
    merge_main_head: str | None,
) -> None:
    observed = replace(GREEN, mergeable="CONFLICTING", ci=None)
    step = loop.decide(observed, replace(START, merge_main_head=merge_main_head))
    expected = ("wait", None) if merge_main_head == HEAD else ("act", "merge_main")
    assert (step.kind, step.action) == expected


@pytest.mark.parametrize("gate_refusal", ["body", "trailer"])
@pytest.mark.parametrize("mergeable", ["MERGEABLE", "CONFLICTING"])
def test_body_or_trailer_refusal_acts_with_body_fix(
    gate_refusal: Literal["body", "trailer"],
    mergeable: Literal["MERGEABLE", "CONFLICTING"],
) -> None:
    observed = replace(GREEN, mergeable=mergeable, gate_refusal=gate_refusal)
    assert loop.decide(observed, START) == loop.Step(
        "act", "fix_body", f"abcd1234 fix the {gate_refusal} the merge gate refused"
    )


def test_conflict_refusal_still_merges_main() -> None:
    observed = replace(GREEN, mergeable="CONFLICTING", gate_refusal="conflict")
    step = loop.decide(observed, START)
    assert (step.kind, step.action) == ("act", "merge_main")


def test_outstanding_run_waits_before_body_fix() -> None:
    observed = replace(GREEN, gate_refusal="body", fix_run_out=True)
    assert loop.decide(observed, START).kind == "wait"


@pytest.mark.parametrize("ci", [None, ("IN_PROGRESS", "")])
def test_unfinished_ci_waits(ci: tuple[str, str] | None) -> None:
    assert loop.decide(replace(GREEN, ci=ci), START) == loop.Step(
        "wait", None, "abcd1234 CI not finished"
    )


def test_failed_ci_needs_model_before_review() -> None:
    observed = replace(GREEN, ci=("COMPLETED", "FAILURE"), review_run="running")
    assert loop.decide(observed, replace(START, review_head=HEAD)) == loop.Step(
        "needs_model", None, "abcd1234 CI FAILURE"
    )


FAILED = replace(GREEN, ci=("COMPLETED", "FAILURE"))


def test_failed_ci_triaged_rerun_acts() -> None:
    assert loop.decide(replace(FAILED, ci_triage="rerun"), START) == loop.Step(
        "act", "rerun_ci", "abcd1234 rerun CI jobs that failed in Set up download"
    )


def test_failed_ci_triaged_escalate_needs_model() -> None:
    assert loop.decide(replace(FAILED, ci_triage="escalate"), START) == loop.Step(
        "needs_model", None, "abcd1234 CI Set up download fault, reruns spent"
    )


@pytest.mark.parametrize("ci_triage", ["fix", None])
def test_failed_ci_triaged_fix_or_untriaged_needs_model(
    ci_triage: Literal["fix"] | None,
) -> None:
    assert loop.decide(replace(FAILED, ci_triage=ci_triage), START) == loop.Step(
        "needs_model", None, "abcd1234 CI FAILURE"
    )


def test_rerun_ci_waits_while_ci_is_unfinished() -> None:
    observed = replace(GREEN, ci=("IN_PROGRESS", ""), ci_triage="rerun")
    assert loop.decide(observed, START) == loop.Step(
        "wait", None, "abcd1234 CI not finished"
    )


def test_conflict_takes_merge_main_before_rerun_ci() -> None:
    observed = replace(FAILED, mergeable="CONFLICTING", ci_triage="rerun")
    step = loop.decide(observed, START)
    assert (step.kind, step.action) == ("act", "merge_main")


@pytest.mark.parametrize(
    ("phase", "decision", "rounds", "kind", "reason"),
    [
        ("running", "APPROVED", 1, "wait", "review running"),
        ("ended_badly", "", 1, "needs_model", "review ended badly"),
        (
            "ended_ok",
            "CHANGES_REQUESTED",
            1,
            "needs_model",
            "2 rounds left, needs a fix brief",
        ),
        (
            "ended_ok",
            "CHANGES_REQUESTED",
            2,
            "needs_model",
            "1 round left, needs a fix brief",
        ),
        ("ended_ok", "CHANGES_REQUESTED", 3, "needs_model", "faulted, no rounds left"),
        ("ended_ok", "APPROVED", 1, "act", "merge"),
    ],
)
def test_review_run_at_head(
    phase: Literal["running", "stalled", "ended_ok", "ended_badly"],
    decision: Literal["", "CHANGES_REQUESTED", "APPROVED"],
    rounds: int,
    kind: Literal["act", "needs_model", "wait"],
    reason: str,
) -> None:
    observed = replace(GREEN, review_run=phase, review_decision=decision)
    recorded = replace(START, review_head=HEAD, rounds=rounds)
    action = "merge" if kind == "act" else None
    assert loop.decide(observed, recorded) == loop.Step(
        kind, action, f"abcd1234 {reason}"
    )


@pytest.mark.parametrize(
    ("observed", "recorded"),
    [
        (
            replace(
                GREEN,
                review_run="ended_ok",
                review_decision="APPROVED",
                approved_at_head=True,
            ),
            replace(START, review_head=OLD_HEAD),
        ),
        (replace(GREEN, review_decision="APPROVED"), START),
        (replace(GREEN, review_run="ended_ok"), replace(START, review_head=HEAD)),
        (replace(GREEN, review_run="stalled"), replace(START, review_head=HEAD)),
        (
            replace(GREEN, review_run="stalled", review_decision="CHANGES_REQUESTED"),
            replace(START, review_head=HEAD),
        ),
    ],
)
def test_review_relaunch_obeys_round_budget(
    observed: loop.Observed, recorded: loop.Recorded
) -> None:
    step = loop.decide(observed, replace(recorded, rounds=loop.MAX_ROUNDS - 1))
    assert step == loop.Step(
        "act", "launch_review", f"abcd1234 launch review round {loop.MAX_ROUNDS}"
    )
    step = loop.decide(observed, replace(recorded, rounds=loop.MAX_ROUNDS))
    assert step == loop.Step("needs_model", None, "abcd1234 faulted")


def test_approval_at_head_can_supply_judgment() -> None:
    observed = replace(GREEN, review_decision="APPROVED", approved_at_head=True)
    assert loop.decide(observed, replace(START, judged_head=OLD_HEAD)).action == "merge"


@pytest.mark.parametrize(
    ("is_draft", "kind", "action", "reason"),
    [
        (False, "act", "merge", "merge"),
        (True, "act", "mark_ready", "mark ready"),
    ],
)
def test_judged_approval_checks_draft(
    kind: Literal["act", "needs_model"],
    action: Literal["merge", "mark_ready"] | None,
    reason: str,
    *,
    is_draft: bool,
) -> None:
    observed = replace(GREEN, review_decision="APPROVED", is_draft=is_draft)
    assert loop.decide(observed, replace(START, judged_head=HEAD)) == loop.Step(
        kind, action, f"abcd1234 {reason}"
    )


@pytest.mark.parametrize(
    ("judged_head", "is_draft"), [(HEAD, False), (None, False), (HEAD, True)]
)
def test_unknown_mergeability_waits(judged_head: str | None, *, is_draft: bool) -> None:
    observed = replace(
        GREEN, review_decision="APPROVED", mergeable="UNKNOWN", is_draft=is_draft
    )
    assert loop.decide(observed, replace(START, judged_head=judged_head)) == loop.Step(
        "wait", None, "abcd1234 GitHub is still computing mergeability"
    )


def test_exhausted_round_budget_needs_model_before_ready() -> None:
    assert loop.decide(
        replace(GREEN, is_draft=True), replace(START, rounds=3)
    ) == loop.Step("needs_model", None, "abcd1234 faulted")


@pytest.mark.parametrize("review_head", [None, HEAD])
def test_changes_requested_without_rereview_needs_fix_brief(
    review_head: str | None,
) -> None:
    observed = replace(GREEN, review_decision="CHANGES_REQUESTED")
    assert loop.decide(observed, replace(START, review_head=review_head)) == loop.Step(
        "needs_model", None, "abcd1234 needs a fix brief"
    )


def test_draft_is_marked_ready_before_review() -> None:
    assert loop.decide(replace(GREEN, is_draft=True), START).action == "mark_ready"


def test_review_launch_names_next_round() -> None:
    assert loop.decide(GREEN, START) == loop.Step(
        "act", "launch_review", "abcd1234 launch review round 1"
    )


@pytest.mark.parametrize("mergeable", ["MERGEABLE", "CONFLICTING"])
def test_held_approval_never_merges(
    mergeable: Literal["MERGEABLE", "CONFLICTING"],
) -> None:
    observed = replace(GREEN, review_decision="APPROVED", mergeable=mergeable)
    assert loop.decide(
        observed, replace(START, judged_head=HEAD, held=True)
    ) == loop.Step("needs_model", None, "abcd1234 HELD, not merged")


def test_rereview_at_same_head_uses_remaining_round() -> None:
    observed = replace(
        GREEN, review_decision="CHANGES_REQUESTED", review_run="ended_ok"
    )
    recorded = replace(START, review_head=HEAD, rereview=True, rounds=2)
    assert loop.decide(observed, recorded) == loop.Step(
        "act", "launch_review", "abcd1234 launch review round 3"
    )


def test_extra_round_allows_fourth_review() -> None:
    assert loop.decide(GREEN, replace(START, rounds=3, extra_rounds=1)) == loop.Step(
        "act", "launch_review", "abcd1234 launch review round 4"
    )
