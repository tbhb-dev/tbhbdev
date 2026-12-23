# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Rerun failed or stuck workflow jobs for the current pull request head."""

import argparse
import datetime as dt
import os
import sys
import time
from typing import TYPE_CHECKING, cast

from tbhbdev.gh_app.shim import RUN_NAME_ENV
from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.metadata import pr_view_args
from tbhbdev.pull_request.run_results import failures, in_progress, job_is_stale
from tbhbdev.pull_request.tools import GH
from tbhbdev.support.timestamps import utc_offset_now
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from collections.abc import Callable

CANCEL_POLLS = 12
CANCEL_PAUSE = 5.0
ALLOWED_CANCEL_WORKFLOWS: dict[str, frozenset[str]] = {
    "tbhb-dev/afakt": frozenset(
        {
            ".github/workflows/ci.yml",
            ".github/workflows/vz.yml",
            ".github/workflows/previews-build.yml",
            ".github/workflows/mac-cache.yml",
        }
    ),
    "tbhb-dev/tbhbdev": frozenset(
        {
            ".github/workflows/ci.yml",
            ".github/workflows/linux-cache-fill.yml",
            ".github/workflows/macos-cache-fill.yml",
        }
    ),
}


def utcnow() -> dt.datetime:
    """The current time in UTC."""
    return dt.datetime.now(dt.UTC)


def pause(seconds: float, *, sleep: Callable[[float], None] = time.sleep) -> None:
    """Sleep between polls of a cancelled run; ``sleep`` is the clock to wait on."""
    sleep(seconds)


def run_view(run_id: object, field: str) -> JSON:
    """A run's ``gh run view --json FIELD`` mapping.

    Raises:
        SystemExit: gh can't read the run.
    """
    done = pr_tools.run(
        [pr_tools.find_tool(GH), "run", "view", str(run_id), "--json", field]
    )
    data = pr_github.gh_data(done)
    if not isinstance(data, dict):
        why = " ".join((done.stderr or done.stdout).split())
        message = f"cannot read run {run_id}: {why}"
        raise SystemExit(message)
    return cast("JSON", data)  # pragma: no mutate


def stuck_job(run_id: object) -> bool:
    """Whether a job of the run has been in progress for over an hour.

    Raises:
        SystemExit: gh can't read the run.
    """
    jobs = cast(
        "list[dict[str, str]]", run_view(run_id, "jobs")["jobs"]
    )  # pragma: no mutate
    return any(
        job["status"] == "in_progress" and job_is_stale(job["startedAt"], utcnow())
        for job in jobs
    )


def finished_as(run_id: object) -> str | None:
    """The run's conclusion once it completes within the bounded polls, else None."""
    for _ in range(CANCEL_POLLS):
        view = run_view(run_id, "status,conclusion")
        if view["status"] == "completed":
            return str(view["conclusion"])
        pause(CANCEL_PAUSE)
    return None


def run_numbers(run_id: object) -> list[object]:
    """The pull request numbers GitHub lists for the run."""
    return cast(
        "list[object]",
        pr_github.gh_json(
            [
                "api",
                f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}",
                "--jq",
                "[.pull_requests[].number]",
            ]
        ),
    )  # pragma: no mutate


def sole_pull_request(run_id: object, number: int) -> bool:
    """Whether the run belongs to the pull request alone.

    A run that lists other pull requests too is theirs as much as ours, so
    cancelling it would hit them; the note names them.
    """
    numbers = run_numbers(run_id)
    if number in numbers and numbers != [number]:
        others = ", ".join(str(n) for n in numbers if n != number)
        print(f"run {run_id} also belongs to PR {others}; skipping", file=sys.stderr)
    return numbers == [number]


def cancel_and_rerun(run_id: str) -> int:
    """Cancel the run, wait until it completes as cancelled, then rerun it."""
    code = pr_github.invoke_gh([GH, "run", "cancel", run_id], "")[0]
    if code:
        return code
    outcome = finished_as(run_id)
    if outcome is None:
        print(f"run {run_id} did not finish cancelling; no rerun", file=sys.stderr)
        return 1
    if outcome != "cancelled":
        print(f"run {run_id} completed as {outcome}; no rerun", file=sys.stderr)
        return 1
    return pr_github.invoke_gh([GH, "run", "rerun", run_id], "")[0]


def rerun_stuck(number: int) -> int:
    """Cancel PR N's stuck current-head run, wait for the cancel, then rerun it.

    Only a ``pull_request`` run on the PR's head commit and head branch
    counts. A fork's PR is refused, because its branch name can collide.

    Raises:
        SystemExit: gh can't read the pull request or its runs.
    """
    done = pr_tools.run(
        [
            pr_tools.find_tool(GH),
            *pr_view_args(number, "headRefOid,headRefName,isCrossRepository"),
        ]
    )
    data = pr_github.gh_data(done)
    if not isinstance(data, dict):
        why = " ".join((done.stderr or done.stdout).split())
        message = f"cannot read PR {number}: {why}"
        raise SystemExit(message)
    meta = cast("JSON", data)  # pragma: no mutate
    if meta["isCrossRepository"]:
        print(f"PR {number} comes from a fork; rerun --stuck refuses", file=sys.stderr)
        return 1
    head = str(meta["headRefOid"])
    runs = pr_github.gh_json(
        [
            "run",
            "list",
            "--commit",
            head,
            "--event",
            "pull_request",
            "--branch",
            str(meta["headRefName"]),
            "--limit",
            "20",
            "--json",
            "databaseId,status,headSha",
        ]
    )
    stuck = [
        item
        for item in in_progress(runs, head)
        if sole_pull_request(item["databaseId"], number)
        and stuck_job(item["databaseId"])
    ]
    if not stuck:
        print(f"no stuck run for the current head of PR {number}", file=sys.stderr)
        return 1
    if pr_github.head_of(number) != head:
        print(f"PR {number} moved to a new head; run again", file=sys.stderr)
        return 1
    return cancel_and_rerun(str(stuck[0]["databaseId"]))


def rerun(number: int) -> int:
    """Rerun the failed runs of PR N's head, and its latest run if cancelled.

    Raises:
        SystemExit: gh can't read the pull request or its runs.
    """
    head = pr_github.head_of(number)
    pages = pr_github.gh_json(
        [
            "api",
            f"repos/{{owner}}/{{repo}}/actions/runs?head_sha={head}&per_page=100",
            "--paginate",
            "--slurp",
        ]
    )
    failed = failures(pages)
    if not failed:
        print(f"no failed run for the current head of PR {number}", file=sys.stderr)
        return 1
    code = 0
    for item in failed:
        result = pr_github.invoke_gh(
            [GH, "run", "rerun", str(item["id"]), "--failed"], ""
        )[0]
        code = code or result
    return code


def rerun_run(run_id: int) -> int:
    """Rerun only the failed jobs of run N, then say which run was started."""
    code = pr_github.invoke_gh([GH, "run", "rerun", str(run_id), "--failed"], "")[0]
    if code == 0:
        print(f"started a rerun of the failed jobs of run {run_id}")
    return code


def cancel_run(run_id: int, reason: str) -> int:
    """Cancel an allowed workflow run outside a managed agent run."""
    if os.environ.get(RUN_NAME_ENV, ""):
        print(
            f"refusing run cancel: cannot run inside a managed agent run "
            f"({RUN_NAME_ENV})",
            file=sys.stderr,
        )
        return 1
    clean_reason = " ".join(reason.split())
    if not clean_reason:
        print("refusing run cancel: --reason must not be empty", file=sys.stderr)
        return 1
    done = pr_tools.run(
        [
            pr_tools.find_tool(GH),
            "api",
            f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}",
        ]
    )
    data = pr_github.gh_data(done)
    if not isinstance(data, dict):
        why = " ".join((done.stderr or done.stdout).split())
        print(f"cannot read run {run_id}: {why}", file=sys.stderr)
        return 1
    meta = cast("JSON", data)
    repo_obj = meta.get("repository")
    repo = (
        str(cast("JSON", repo_obj).get("full_name") or "")
        if isinstance(repo_obj, dict)
        else ""
    )
    workflow_path = str(meta.get("path") or "")
    workflow = str(meta.get("name") or workflow_path)
    branch = str(meta.get("head_branch") or "")
    event = str(meta.get("event") or "")
    status = str(meta.get("status") or "")
    conclusion = str(meta.get("conclusion") or "")
    allowed = ALLOWED_CANCEL_WORKFLOWS.get(repo)
    if allowed is None:
        repos = ", ".join(sorted(ALLOWED_CANCEL_WORKFLOWS))
        print(
            f"refusing run cancel: {repo or '(unknown)'} is not allowed "
            f"(only {repos})",
            file=sys.stderr,
        )
        return 1
    if workflow_path not in allowed:
        print(
            f"refusing run cancel: workflow {workflow} "
            f"({workflow_path or 'unknown'}) in {repo} is not allowed",
            file=sys.stderr,
        )
        return 1
    stamp = utc_offset_now()
    fields = (
        f"run-cancel repo={repo} run={run_id} workflow={workflow!r} "
        f"branch={branch} event={event}"
    )
    if status == "completed":
        print(
            f"{stamp} {fields} result=already-completed "
            f"conclusion={conclusion} reason={clean_reason}"
        )
        return 0
    print(f"stopping {repo} workflow={workflow} branch={branch} event={event}", file=sys.stderr)
    stopped = pr_tools.run(
        [pr_tools.find_tool(GH), "run", "cancel", str(run_id), "--repo", repo],
        stdin="",
    )
    if stopped.returncode != 0:
        print(stopped.stdout, end="")
        print(stopped.stderr, end="", file=sys.stderr)
        return stopped.returncode
    print(f"{stamp} {fields} result=cancelled reason={clean_reason}")
    return 0


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    """Build the parser for `tbhbdev run`."""
    parser = argparse.ArgumentParser(
        prog=prog, description="Manage a workflow run."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    again = sub.add_parser("rerun")
    again.add_argument("run_id", type=int)
    again.add_argument("--failed", action="store_true", required=True)
    cancel = sub.add_parser("cancel")
    cancel.add_argument("run_id", type=int)
    cancel.add_argument("--reason", required=True, metavar="TEXT")
    return parser


def main(argv: list[str], prog: str) -> int:
    """Run `rerun RUN_ID --failed` or `cancel RUN_ID --reason TEXT`."""
    args = build_parser(prog).parse_args(argv)
    if args.command == "cancel":
        return cancel_run(args.run_id, args.reason)
    return rerun_run(args.run_id)
