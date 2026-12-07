"""Pick the next step for a pull request from one observation."""

from dataclasses import dataclass
from typing import Literal

MAX_ROUNDS = 3

type _Kind = Literal["done", "wait", "act", "needs_model", "stop"]
type _Action = Literal[
    "merge_main", "mark_ready", "launch_review", "merge", "rerun_ci", "fix_body"
]


@dataclass(frozen=True)
class Observed:
    """Current pull request fields and the phases of its recorded runs."""

    state: Literal["OPEN", "MERGED", "CLOSED"]
    head: str
    is_draft: bool
    mergeable: Literal["MERGEABLE", "CONFLICTING", "UNKNOWN"]
    review_decision: Literal["APPROVED", "CHANGES_REQUESTED", ""]
    ci: tuple[str, str | None] | None
    ci_triage: Literal["rerun", "fix", "escalate"] | None
    approved_at_head: bool
    fix_run_out: bool
    merge_main_run_out: bool
    review_run: Literal["running", "stalled", "ended_ok", "ended_badly"] | None
    gate_refusal: Literal["body", "trailer", "conflict"] | None = None


@dataclass(frozen=True)
class Recorded:
    """State recorded by the loop before this observation."""

    rounds: int
    extra_rounds: int
    review_head: str | None
    judged_head: str | None
    held: bool
    rereview: bool
    merge_main_head: str | None


@dataclass(frozen=True)
class Step:
    """The step to take and its short, head-specific reason."""

    kind: _Kind
    action: _Action | None
    reason: str


def _step(head: str, kind: _Kind, reason: str, action: _Action | None = None) -> Step:
    return Step(kind, action, f"{head[:8]} {reason}")


def _failed_ci_step(observed: Observed) -> Step:
    head = observed.head
    match observed.ci_triage:
        case "rerun":
            return _step(
                head, "act", "rerun CI jobs that failed in Set up download", "rerun_ci"
            )
        case "escalate":
            return _step(head, "needs_model", "CI Set up download fault, reruns spent")
        case _:
            conclusion = observed.ci[1] if observed.ci else None
            return _step(head, "needs_model", f"CI {conclusion}")


def _refusal_step(observed: Observed, recorded: Recorded) -> Step | None:
    head = observed.head
    if observed.mergeable == "UNKNOWN":
        return _step(head, "wait", "GitHub is still computing mergeability")
    if observed.gate_refusal in ("body", "trailer"):
        # A merge from main cannot change the body or a trailer the gate reads.
        return _step(
            head,
            "act",
            f"fix the {observed.gate_refusal} the merge gate refused",
            "fix_body",
        )
    if observed.mergeable == "CONFLICTING" and not recorded.held:
        return (
            _step(head, "wait", "merge-main already attempted at this head")
            if recorded.merge_main_head == head
            else _step(head, "act", "merge main to resolve conflicts", "merge_main")
        )
    return None


def _checks_step(observed: Observed, recorded: Recorded) -> Step | None:
    head = observed.head
    if observed.state != "OPEN":
        return _step(head, "done", f"PR {observed.state.lower()}")
    if observed.fix_run_out or observed.merge_main_run_out:
        return _step(head, "wait", "CI fix or merge-main run still out")
    if step := _refusal_step(observed, recorded):
        return step
    if observed.ci is None or observed.ci[0] != "COMPLETED":
        return _step(head, "wait", "CI not finished")
    if observed.ci[1] != "SUCCESS":
        return _failed_ci_step(observed)
    return None


def _next_review_step(observed: Observed, recorded: Recorded, rounds_left: int) -> Step:
    head = observed.head
    if rounds_left <= 0:
        return _step(head, "stop", "faulted")
    if observed.is_draft:
        return _step(head, "act", "mark ready", "mark_ready")
    return _step(
        head, "act", f"launch review round {recorded.rounds + 1}", "launch_review"
    )


def _review_run_step(
    observed: Observed, recorded: Recorded, rounds_left: int
) -> Step | None:
    head = observed.head
    if recorded.review_head != head:
        return (
            _next_review_step(observed, recorded, rounds_left)
            if observed.review_run is not None
            and observed.review_decision == "APPROVED"
            else None
        )

    match observed.review_run, observed.review_decision:
        case "running", _:
            return _step(head, "wait", "review running")
        case ("stalled", _) | ("ended_ok", ""):
            return _next_review_step(observed, recorded, rounds_left)
        case "ended_badly", _:
            return _step(head, "needs_model", "review ended badly")
        case "ended_ok", "CHANGES_REQUESTED" if not (
            recorded.rereview and rounds_left > 0
        ):
            if rounds_left <= 0:
                reason = "faulted, no rounds left"
            else:
                unit = "round" if rounds_left == 1 else "rounds"
                reason = f"{rounds_left} {unit} left, needs a fix brief"
        case _:
            return None
    kind: _Kind = "stop" if reason.startswith("faulted") else "needs_model"
    return _step(head, kind, reason)


def _approved_step(observed: Observed, recorded: Recorded) -> Step | None:
    head = observed.head
    judged = (
        recorded.judged_head == head
        or observed.approved_at_head
        or (recorded.review_head == head and observed.review_run == "ended_ok")
    )
    if not judged:
        return None
    if recorded.held:
        return _step(head, "stop", "HELD, not merged")
    if observed.is_draft:
        return _step(head, "act", "mark ready", "mark_ready")
    return _step(head, "act", "merge", "merge")


def decide(observed: Observed, recorded: Recorded) -> Step:
    """Return the first applicable PR loop step."""
    rounds_left = MAX_ROUNDS + recorded.extra_rounds - recorded.rounds
    step = _checks_step(observed, recorded) or _review_run_step(
        observed, recorded, rounds_left
    )
    if step is not None:
        return step
    if observed.review_decision == "APPROVED":
        return _approved_step(observed, recorded) or _next_review_step(
            observed, recorded, rounds_left
        )
    if (
        rounds_left > 0
        and observed.review_decision == "CHANGES_REQUESTED"
        and recorded.review_head in (None, observed.head)
        and not recorded.rereview
    ):
        return _step(observed.head, "needs_model", "needs a fix brief")
    return _next_review_step(observed, recorded, rounds_left)
