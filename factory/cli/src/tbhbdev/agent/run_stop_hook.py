"""Keep a headless run working until it meets its profile's stop condition."""

import argparse
import contextlib
import json
import os
import re
import sys
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, NotRequired, TypedDict, cast

from tbhbdev.agent import push, review_post, runfiles
from tbhbdev.identity.records import as_str, parse_line
from tbhbdev.identity.storage import read_tail
from tbhbdev.pull_request import size_gate
from tbhbdev.pull_request.size_gate import SIZE_REVIEW, size_verdict
from tbhbdev.support.files import append_text
from tbhbdev.support.git import git
from tbhbdev.support.hook_input import read_hook_stdin
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from tbhbdev.agent.model import RunRequest

ENV = "TBHBDEV_RUN_STOP"
MAX_BLOCKS = 3
VERDICT = re.compile(r"VERDICT:[ \t]+(?:GO|BLOCK|NO-GO)(?:[ \t]+[0-9a-f]{40})?[ \t]*")


class StopRun(TypedDict):
    """Stop context set by run-host for this exec only."""

    profile: str
    workspace: str
    reference: str
    start: str | None
    counter: str
    log: str
    commands: NotRequired[str]
    size_head: NotRequired[str]
    rewrite_bases: NotRequired[list[str]]
    default_ref: NotRequired[str]
    plans_dir: NotRequired[str]


def run_context(
    request: RunRequest,
    workspace: str,
    files: runfiles.RunFiles,
    tmpdir: Path,
    start: str | None,
) -> StopRun:
    """Pass the run's completion conditions to its Stop hook."""
    context = StopRun(
        profile=request.profile.value,
        workspace=workspace,
        reference=f"refs/heads/agent/{files.name}",
        start=start,
        counter=str(tmpdir / "stop-count"),
        log=str(files.path("log")),
    )
    if context["profile"] == "review":
        # `tbhbdev.guard.review_commands` records each command there.
        context["commands"] = str(files.path("commands.jsonl"))
    if request.variant == SIZE_REVIEW:
        context["size_head"] = request.commit or ""
    if start is not None and request.start_ref is not None:
        refs, _ = push.local_refs(Path(workspace))
        context["rewrite_bases"] = list(dict.fromkeys(refs.values()))
        # The run may rebase onto an advanced default branch; the counter
        # leaves that branch's lines out, as it does for a stacked pull request.
        code, default = git(
            "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", cwd=Path(workspace)
        )
        if code == 0 and default.startswith("refs/remotes/origin/"):
            context["default_ref"] = default
    return context


def plan_context(
    workspace: str,
    files: runfiles.RunFiles,
    tmpdir: Path,
    plans_dir: Path,
) -> StopRun:
    """Pass the split planning phase's completion conditions to its Stop hook."""
    return StopRun(
        profile="build",
        workspace=workspace,
        reference=f"refs/heads/agent/{files.name}",
        start=None,
        counter=str(tmpdir / "plan-stop-count"),
        log=str(files.path("log")),
        plans_dir=str(plans_dir),
    )


def final_output(harness: str, data: JSON) -> str:
    """Return only the latest assistant response from the Stop event."""
    if harness != "antigravity":
        return as_str(data.get("last_assistant_message")) or ""
    transcript = as_str(data.get("transcriptPath"))
    if transcript is None:
        return ""
    # Antigravity's compact transcript can truncate the end of the response,
    # where the verdict belongs.
    full = Path(transcript).with_name("transcript_full.jsonl")
    lines = read_tail(full, 2**20) or read_tail(Path(transcript), 2**20) or []
    for line in reversed(lines):
        entry = parse_line(line) or {}
        if entry.get("type") == "PLANNER_RESPONSE":
            return as_str(entry.get("content")) or ""
    return ""


def _plan_reason(plans: str) -> str | None:
    try:
        found = runfiles.plan_files(Path(plans))
        empty = len(found) == 1 and not found[0].read_text(errors="replace").strip()
    except OSError:
        found, empty = list[Path](), False
    if len(found) != 1:
        verb = "Leave" if found else "Save"
        return f"{verb} exactly one Markdown plan file in {plans} before finishing."
    if empty:
        return f"Write the plan into {found[0]} before finishing."
    return None


def build_reason(run: StopRun) -> str | None:
    """Check the run checkout and the history of its branch."""
    workspace = Path(run["workspace"])
    status, tracked = git(
        "-c",
        "core.fsmonitor=false",
        "--no-optional-locks",
        "status",
        "--porcelain=v1",
        "--untracked-files=no",
        "--ignore-submodules=dirty",
        cwd=workspace,
    )
    if status:
        return "Restore the run worktree and branch so Git can check the build."
    plans = run.get("plans_dir")
    if tracked:
        return (
            "Discard tracked changes in the worktree and leave "
            "implementation to the builder."
            if plans is not None
            else "Check git status and commit the intended tracked changes."
        )
    if plans is not None:
        return _plan_reason(plans)
    start = run["start"]
    if start is not None:
        rewrite_bases = run.get("rewrite_bases")
        history = (
            (f"--ancestry-path={start}",)
            if rewrite_bases is None
            else tuple(f"^{base}" for base in rewrite_bases)
        )
        _, commit = git(
            "--no-replace-objects",
            "rev-list",
            "-1",
            *history,
            f"{start}..{run['reference']}",
            "--",
            cwd=workspace,
        )
        if not commit:
            return "Finish the build and commit the result on the run branch."
        return size_reason(run, start)
    return None


def size_reason(run: StopRun, start: str) -> str | None:
    """Tell the run its branch is over the size limit before it stops."""
    reference = run["reference"]
    try:
        with contextlib.chdir(run["workspace"]):
            counter = partial(
                size_gate.size_counts,
                start,
                reference,
                default_ref=run.get("default_ref"),
                head_branch=reference.removeprefix("refs/heads/"),
            )
            counts = size_gate.counts_with_variable(counter)
    except size_gate.SizeCountError, OSError:
        return None
    if counts.failed is None:
        return None
    count, limit = (
        (counts.code_lines, counts.code_limit)
        if counts.failed == "code"
        else (counts.raw_lines, counts.raw_limit)
    )
    return (
        f"The branch has {count} {counts.failed} lines, limit {limit}: pull "
        "request creation refuses it. Trim the change or split it to a first "
        "slice that fits, commit it, and say in the pull request what remains. "
        f"{counts.note}"
    ).rstrip()


def draft_scan_reason(workspace: Path) -> str | None:
    """Tell a reviewer its draft failed the secret scan before it exits."""
    found = review_post.draft_scan_problems(workspace)
    if found is None:
        return None
    number, problems = found
    if not problems:
        return None
    findings = "; ".join(f"{why} (line {line})" for line, why in problems)
    return (
        f"The review draft failed the secret scan: {findings}. "
        f"Rewrite the flagged lines in the draft, run `tbhbdev review check "
        f"{number} --no-lint`, and finish with your verdict."
    )


def review_reason(run: StopRun, answer: str) -> str | None:
    """Check the verdict's format, the draft's event, and the secret scan."""
    if "size_head" in run:
        size_head = run["size_head"]
        final_line = answer.rstrip().rpartition("\n")[2]
        if size_verdict(final_line, size_head):
            return None
        return (
            f"Finish the sizing review with VERDICT: SPLIT {size_head} "
            f"or VERDICT: OVERRIDE {size_head} as the final line."
        )
    verdicts = [line for line in answer.splitlines() if VERDICT.fullmatch(line)]
    if not verdicts:
        return (
            "Finish the review and include a VERDICT: GO, VERDICT: BLOCK or "
            "VERDICT: NO-GO line."
        )
    workspace = Path(run["workspace"])
    if why := review_post.draft_event_problem(workspace, verdicts[-1].split()[1]):
        return (
            f"The review contradicts itself: {why}. Correct the one that's wrong, "
            "and finish with your verdict."
        )
    return draft_scan_reason(workspace)


def retry(run: StopRun, reason: str) -> bool:
    """Record at most three blocks, even with concurrent Stop callbacks."""
    count = Path(run["counter"])
    with runfiles.locked(count.with_suffix(".lock")):
        try:
            blocked = int(count.read_text())
        except FileNotFoundError:
            blocked = 0
        if blocked >= MAX_BLOCKS:
            append_text(
                Path(run["log"]),
                f"run-stop-hook: allowing stop after {MAX_BLOCKS} blocks. {reason}\n",
            )
            return False
        runfiles.atomic(count, str(blocked + 1))
    return True


def main(argv: list[str], prog: str) -> int:
    """Respond to the harness using its Stop hook protocol."""
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    parser.add_argument("harness", choices=("claude", "codex", "antigravity"))
    harness = parser.parse_args(argv).harness
    context = os.environ.get(ENV)
    if not context:
        return 0
    data = read_hook_stdin()
    if harness == "antigravity" and data.get("terminationReason") not in (
        "NO_TOOL_CALL",
        "TERMINAL_STEP_TYPE",
    ):
        return 0
    run = cast("StopRun", json.loads(context))
    if run["profile"] == "build":
        reason = build_reason(run)
    elif run["profile"] == "review":
        reason = review_reason(run, final_output(harness, data))
    else:
        reason = None
    try:
        if reason and retry(run, reason):
            decision = "continue" if harness == "antigravity" else "block"
            print(json.dumps({"decision": decision, "reason": reason}))
    except OSError, ValueError:
        print(
            "run-stop-hook: allowing stop because retry state is unavailable",
            file=sys.stderr,
        )
    return 0
