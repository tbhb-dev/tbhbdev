# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Run `tbhbdev pr ready`, queueing what GitHub won't arm with auto-merge."""

import time
from functools import partial
from typing import TYPE_CHECKING, cast

from tbhbdev.merge import write
from tbhbdev.merge.evidence import PASSING_STATES
from tbhbdev.merge.github import branch_rules, queue_state
from tbhbdev.merge.options import merge_args
from tbhbdev.merge.queue import queue_removal, queue_result
from tbhbdev.merge.rules import requires_queue
from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.arguments import build_parser
from tbhbdev.pull_request.metadata import pr_view_args
from tbhbdev.pull_request.ready import ready
from tbhbdev.support import polling
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

HOST = "github.com"
VIEW_FIELDS = "headRefOid,baseRefName,mergeStateStatus,title"
# About as long as `merge`'s `verify_head` waits for GitHub to work out a PR.
SETTLE_SECONDS = 3


def merge_view(number: int, repo: str) -> JSON:
    """PR N's head, base, title and merge state.

    Raises:
        SystemExit: gh can't read the pull request.
    """
    done = pr_tools.gh(pr_view_args(number, VIEW_FIELDS, repo=repo))
    data = pr_github.gh_data(done)
    if not isinstance(data, dict):
        why = " ".join((done.stderr or done.stdout).split())
        message = f"cannot read the pull request: {why}"
        raise SystemExit(message)
    return cast("JSON", data)  # pragma: no mutate


def settled_view(
    number: int,
    repo: str,
    sleep: Callable[[float], None] | None,
    monotonic: Callable[[], float],
) -> JSON:
    """PR N's view, read again for a while as long as its merge state is UNKNOWN."""
    views: list[JSON] = []

    def known() -> bool:
        views.append(merge_view(number, repo))
        return views[-1]["mergeStateStatus"] != "UNKNOWN"

    polling.until(
        known,
        deadline=monotonic() + SETTLE_SECONDS,
        interval=1,
        monotonic=monotonic,
        sleep=sleep,
    )
    return views[-1]


def queue_refused(
    number: int,
    repo: str,
    refusal: str,
    *,
    sleep: Callable[[float], None] | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> None:
    """Handle PR N, for which GitHub refused auto-merge.

    A pull request that has auto-merge or a queue entry is done. One that could
    merge at once goes into the base branch's merge queue at the head just read.
    Without a merge queue this only warns, because `gh pr merge` would merge.

    Raises:
        SystemExit: The pull request isn't confirmed as armed or queued.
    """
    state = queue_state(repo, number, host=HOST)
    removal = queue_removal(state)[0]
    if state.get("autoMergeRequest") or state.get("isInMergeQueue"):
        print(queue_result(state, number, removal))
        return
    view = settled_view(number, repo, sleep, monotonic)
    if not requires_queue(branch_rules(repo, str(view["baseRefName"]), host=HOST)):
        pr_github.warn_auto_merge_off(str(number), refusal)
        return
    if view["mergeStateStatus"] not in PASSING_STATES:
        message = f"mergeStateStatus={view['mergeStateStatus']}"
        raise SystemExit(message)
    # The queue ignores the subject and message: it uses the pull request's body.
    words = merge_args(number, str(view["headRefOid"]), str(view["title"]))
    words += ["--repo", f"{HOST}/{repo}"]
    done = write.gh_write("ready", (repo, number), words)
    if done.returncode != 0:
        raise SystemExit(" ".join((done.stderr or done.stdout).split()))
    print(queue_result(queue_state(repo, number, host=HOST), number, removal))


def main(
    argv: Sequence[str],
    prog: str | None = None,
    *,
    sleep: Callable[[float], None] | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> int:
    """Parse `ready N [N...]` and run it; ``sleep`` and ``monotonic`` are the clock."""
    args = build_parser(prog).parse_args(argv)
    return ready(args.pr, partial(queue_refused, sleep=sleep, monotonic=monotonic))
