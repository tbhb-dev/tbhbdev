# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Triage CI at the current pull request head."""

import json
from typing import cast

from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.ci_fix_failures import CheckRun, failed_jobs, triage
from tbhbdev.pull_request.tools import GH


def triage_pr(number: int, reruns: int) -> int:
    """Print one JSON observation for the current head.

    Raises:
        SystemExit: gh cannot read the head, check runs, or selected job log.
    """
    head = pr_github.head_of(number)
    pages = pr_github.gh_json(
        [
            "api",
            f"repos/{{owner}}/{{repo}}/commits/{head}/check-runs?per_page=100",
            "--paginate",
            "--slurp",
        ]
    )
    check_runs = [
        run for page in pages for run in cast("list[CheckRun]", page["check_runs"])
    ]
    logs: dict[int, str] = {}
    if jobs := failed_jobs(check_runs, head):
        job_id = jobs[0][0]
        done = pr_tools.run(
            [pr_tools.find_tool(GH), "run", "view", "--job", str(job_id), "--log"]
        )
        if done.returncode:
            why = " ".join((done.stderr or done.stdout).split())
            message = f"cannot read log for check run {job_id}: {why}"
            raise SystemExit(message)
        logs[job_id] = done.stdout
    action, message = triage(check_runs, head, logs, reruns) or (None, "")
    print(json.dumps({"head": head[:8], "action": action, "text": message}))
    return 0
