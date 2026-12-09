"""Score generic and Go briefs on a frozen tree and gate the Go activation."""

from collections import Counter
from dataclasses import dataclass
from importlib.resources import files
from typing import TYPE_CHECKING

from tbhbdev.support import go_activation
from tbhbdev.support.go_activation import Comparison, Totals

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

_PROMPTS = "review_prompt_data"
_ABLATION = "without-"
# The Go arm may spend at most 1.5 times the generic tokens: 3 / 2.
_TOKEN_NUMERATOR, _TOKEN_DENOMINATOR = 3, 2


class EvalError(ValueError):
    """The evaluation input or the saved state refuses the requested step."""


@dataclass(frozen=True)
class Run:
    """One scored build run: the arm, the task and its outcome counts."""

    arm: str
    task: str
    violations: int
    rounds: int
    tokens: int


def go_sections() -> tuple[str, ...]:
    """Return the rule IDs of the Go lens, the sections to ablate."""
    text = files("tbhbdev.review").joinpath(_PROMPTS, "go.txt").read_text("utf-8")
    return tuple(
        line[2:].split(maxsplit=1)[0] for line in text.splitlines() if line[:3] == "- G"
    )


def compare(frozen: str, digest: str, runs: Iterable[Run]) -> Comparison:
    """Total each arm over the same tasks and apply the activation gate."""
    sections = go_sections()
    arms = {"generic", "go", *(f"{_ABLATION}{section}" for section in sections)}
    by_arm: dict[str, list[Run]] = {}
    for run in runs:
        if run.arm not in arms:
            message = f"Unknown arm: {run.arm}"
            raise EvalError(message)
        by_arm.setdefault(run.arm, []).append(run)
    for arm in sorted(arms - by_arm.keys()):
        message = f"Missing runs for arm: {arm}"
        raise EvalError(message)
    counts = {
        frozenset(Counter(r.task for r in arm_runs).items())
        for arm_runs in by_arm.values()
    }
    if len(counts) != 1:
        message = "Every arm must score the same tasks the same number of times"
        raise EvalError(message)
    totals = {arm: _total(arm_runs) for arm, arm_runs in by_arm.items()}
    generic, go = totals["generic"], totals["go"]
    ablations = {s: totals[f"{_ABLATION}{s}"] for s in sections}
    return Comparison(
        frozen=frozen,
        fingerprint=digest,
        generic=generic,
        go=go,
        ablations=ablations,
        cuttable=tuple(
            s
            for s, t in ablations.items()
            if (t.violations, t.rounds) <= (go.violations, go.rounds)
        ),
        passed=(
            go.violations <= generic.violations
            and go.rounds <= generic.rounds
            and go.tokens * _TOKEN_DENOMINATOR <= generic.tokens * _TOKEN_NUMERATOR
        ),
    )


def _total(runs: list[Run]) -> Totals:
    return Totals(
        sum(r.violations for r in runs),
        sum(r.rounds for r in runs),
        sum(r.tokens for r in runs),
    )


def save(path: Path, comparison: Comparison) -> None:
    """Record the comparison with the Go switch off."""
    go_activation.write(path, comparison, active=False)


def activate(path: Path, digest: str) -> None:
    """Switch the Go briefs on if the saved comparison passed for this digest."""
    state = go_activation.read(path)
    if state is None:
        message = "No comparison recorded; run the evaluation first"
        raise EvalError(message)
    comparison, _ = state
    if comparison.fingerprint != digest:
        message = "Standards or templates changed since the comparison. Rerun it"
        raise EvalError(message)
    if not comparison.passed:
        message = "The Go arm did not pass the comparison"
        raise EvalError(message)
    go_activation.write(path, comparison, active=True)
