"""Render the PR loop's instructions for one review run."""

import argparse
import sys
from dataclasses import dataclass

from tbhbdev.agent.driver import design_report
from tbhbdev.merge.loop_decide import MAX_ROUNDS

_TEMPLATE = "<!-- template: review-round.v3 v3 -->"
NO_TESTS = (
    "Judge the change by reading the diff and the code. Run no tests, no linters, no "
    "Bazel, no pytest, no ruff, no pylint, no Gazelle, no coverage, no mutation probes "
    "and no CI reads. The only commands you may run are read-only git (diff, log, "
    "show, grep) and `tbhbdev review draft|check`. CI is checked before merge, "
    "not by you. Decide from reading alone and do not wait for CI."
)
_CHECK_DRAFT = (
    "Before your final message, run `tbhbdev review check {pr}`. If the check "
    "fails, fix the draft and run the check again, up to 3 tries. After 3 failed "
    "tries, stop and print the failing check output."
)
_VERDICT = (
    "The very last line of your final answer must be exactly "
    "`VERDICT: GO` or `VERDICT: BLOCK`."
)
_REVIEW_RULES = (
    "Judge the structure as well as the behavior. For Python changes, report as "
    "findings: code or imports added to a package `__init__.py`; a name imported from "
    "a package root instead of the module that defines it; a low-level module gaining "
    "an import of command, parser or launch code; a module taking on an unrelated "
    "second job; a test that imports far more than the module it tests. Adding code or "
    "imports to a package `__init__.py` is a BLOCK. If the repository has a design "
    "guidelines document, check the change against it and cite the rule in each "
    "finding.\n"
    "A review with no findings is a normal, good result and is the expected outcome "
    "for a small correct change. You are not judged by how many findings you report; "
    "a finding that is not a real defect here counts against the review. Do not look "
    "for something to report.\n"
    "A finding must name a situation that happens in this system as it is run today: "
    "two committers (the operator and the agent account), hosts and repositories we "
    "own, inputs our own tools produce. Do not write findings about inputs nobody here "
    "produces (odd encodings, hostile users, other platforms, future scale, "
    "hypothetical callers). Such a case is not a finding at any severity; leave it "
    "out. Also flag as a finding any code in the diff that handles a case that cannot "
    "occur here, or an option, layer or abstraction with one user: the fix for that "
    "is deletion.\n"
    "In round 2 or later, judge only whether the earlier findings are fixed and "
    "whether the fix itself broke something. Do not raise new findings on lines the "
    "fix did not change.\n"
    "VERDICT RULE. Approve unless a finding breaks basic use of the change, loses "
    "data, leaks private information, or breaks a rule that a merge check enforces. "
    "Tell the second kind by looking: the check exists in CI or in the pre-push gate "
    "(a lint, a test, a size or schema gate). A guidance line in AGENTS.md or a design "
    "document that no check enforces is not a rule a merge check enforces; a finding "
    "on it is TECH-DEBT. The one structural BLOCK is code or imports added to a "
    "package `__init__.py`; every other structural finding is TECH-DEBT.\n"
    "Classify every finding as BLOCK, TECH-DEBT or SECURITY-DEBT. The review tool "
    "turns a P0 or P1 finding into REQUEST_CHANGES, so write a finding as P1 only when "
    "it is a BLOCK, and never otherwise. Put the BLOCK findings in Findings. Put every "
    "TECH-DEBT and SECURITY-DEBT finding in Suggestions, each bullet starting "
    "`S<n>: Debt, not blocking (TECH-DEBT):` or "
    "`S<n>: Debt, not blocking (SECURITY-DEBT):` (at most five; keep the rest of the "
    "25 words to the cited line and the situation). Debt findings never hold the "
    "merge; debt goes in the review report only, never `issue create`.\n"
    "Every finding, BLOCK or debt, cites the file and line and names a situation that "
    "occurs on our hosts with our two committers. If you cannot name that situation, "
    "leave the finding out. The verdict is GO unless there is a BLOCK, and a review "
    f"with only debt findings is an approval. {_VERDICT}"
)


@dataclass(frozen=True)
class ReviewTarget:
    repository: str
    number: int
    base_ref: str
    base_commit: str
    head: str


def review_brief(
    target: ReviewTarget,
    round_number: int,
    *prior_heads: *tuple[str | None, str | None],
) -> str:
    """Return the brief at head, given the previous review and pre-merge heads."""
    previous_head, merged_from = prior_heads
    name = target.repository.rsplit("/", 1)[-1]
    pr, head, base = target.number, target.head, target.base_ref
    evidence = design_report.section(target.repository, pr, target.base_commit, head)
    commands = (
        f"Use `tbhbdev review draft {pr}` and `tbhbdev review check`. "
        f"{_CHECK_DRAFT.format(pr=pr)}"
    )
    if merged_from is not None:
        return (
            f"{_TEMPLATE}\n"
            f"# Review {name}#{pr} after a merge with main, head {head[:12]}\n\n"
            f"Pull request {pr} was approved at {merged_from}. Since then the only "
            "change is that main was merged into the branch, with conflicts "
            f"resolved; head is now {head}. The approval of the PR's own change "
            "stands and is not yours to reopen.\n"
            "Judge one thing: the merge. Compare "
            f"`git diff origin/{base}...{merged_from}` (the PR's change as it was) "
            f"with `git diff origin/{base}...{head}` (as it is now). A finding is a "
            "part of the PR's change that the merge dropped or altered, or a change "
            "from main that the resolution undid. Raise nothing else, at any "
            "severity. No findings is the expected result.\n"
            f"{NO_TESTS}\n"
            f"{commands}\n"
            f"{_VERDICT}\n\n{evidence}"
        )

    lines = [
        _TEMPLATE,
        f"# Review {name}#{pr}, round {round_number} of {MAX_ROUNDS}, head {head[:12]}",
        "",
        (
            f"Review pull request {pr} of this repository at the head pinned in your "
            f"checkout, {head}. Read the PR description for what it claims, then read "
            f"`git diff origin/{base}...{head}`."
        ),
    ]
    if round_number > 1 and previous_head:
        lines.append(
            f"This is round {round_number}. The earlier review judged {previous_head}. "
            f"Read `git diff {previous_head} {head}`, check each earlier finding is "
            "fixed, and check the fix added no new defect. Do not reopen what was "
            "already accepted."
        )
    if round_number >= MAX_ROUNDS:
        lines.append("This is the last round for this PR.")
    lines.extend(
        (
            NO_TESTS,
            f"{commands} The review template sets the format.",
            _REVIEW_RULES,
        )
    )
    return "\n".join(lines) + f"\n\n{evidence}"


def main(argv: list[str], prog: str) -> int:
    """Write a review brief from the coordinator's pinned PR metadata."""
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    parser.add_argument("number", type=int)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--base-ref", required=True)
    parser.add_argument("--base-commit", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--round", type=int, required=True)
    parser.add_argument("--previous-head")
    parser.add_argument("--merged-from")
    args = parser.parse_args(argv)
    target = ReviewTarget(
        args.repo, args.number, args.base_ref, args.base_commit, args.head
    )
    sys.stdout.write(
        review_brief(target, args.round, args.previous_head, args.merged_from)
    )
    return 0
