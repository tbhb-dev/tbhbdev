"""Prepare a review that runs in afakt, with a client in place of a harness."""

import json
import os
import re
import sys
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tbhbdev.agent import (
    afakt_answer,
    credentials,
    process_group,
    review_post,
    runfiles,
    worktree_checkout,
)
from tbhbdev.agent.decisions import repo, run_state
from tbhbdev.agent.model import Harness, Invalid, Profile
from tbhbdev.agent.run_host import preflight
from tbhbdev.agent.run_host.paths import planned_paths
from tbhbdev.agent.run_host.state import Prepared
from tbhbdev.content.review_commands import allowed_commands

if TYPE_CHECKING:
    from tbhbdev.agent.run_host.state import Run
    from tbhbdev.support.json import JSON
    from tbhbdev.support.model import Afakt

REPOSITORY = (repo.DEFAULT_GIT_HOST, repo.DEFAULT_ORG, "afakt")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
COMMIT = re.compile(r"[0-9a-f]{40}")
SHORTEST, LONGEST = 600, 7200
# The launch ends first, then the client, and then the run at its own limit.
LAUNCH_MARGIN, CLIENT_MARGIN = 120, 30


def _source(run: Run) -> str:
    """The key of the run's profile in `llm_profiles`: only Claude has sources."""
    return run.request.claude_profile or Harness.CODEX.value


def checked_limit(run: Run, table: Afakt) -> int:
    """The run's time limit in seconds, if afakt can take the run.

    Raises:
        Invalid: It can't. The message says what the run needs.
    """
    request = run.request
    attributes = dict(request.attributes)
    number = attributes.get("tbhb.brief.pr", "")
    merge_base = attributes.get("tbhb.run.merge_base", "")
    limit = run_state.time_limit(request.timeout, run.settings.max_run_minutes) or 0
    needs = {
        "to be a review of tbhb-dev/afakt with claude or codex": (
            request.profile is Profile.REVIEW
            and repo.parts(request.repo) == REPOSITORY
            and request.harness in {Harness.CLAUDE, Harness.CODEX}
        ),
        "another variant than size-review": request.variant != review_post.SIZE_REVIEW,
        "an effort from low to max": request.effort in EFFORTS,
        "a positive number in tbhb.brief.pr": afakt_answer.NUMBER.fullmatch(number),
        "a full commit ID in tbhb.run.merge_base": COMMIT.fullmatch(merge_base),
        f"an entry in llm_profiles for {_source(run)}": (
            _source(run) in dict(table.llm_profiles)
        ),
        "a time limit from 600 to 7200 seconds": SHORTEST <= limit <= LONGEST,
    }
    for need, met in needs.items():
        if not met:
            message = f"a run in afakt needs {need}"
            raise Invalid(message)
    return limit


def launch_request(run: Run, table: Afakt, limit: int, folder: str) -> JSON:
    """The launch as afakt's API takes it, without the prompt.

    Only this function knows the names of the API's fields.
    """
    return {
        "worker": table.worker,
        "harness": run.request.harness.value,
        "llm_profile": dict(table.llm_profiles)[_source(run)],
        "model": run.request.model,
        "effort": run.request.effort,
        "harness_settings": {"allowed_commands": allowed_commands()},
        "image_digest": table.image,
        "time_limit_seconds": limit - LAUNCH_MARGIN,
        "repository": {"folder": folder, "commit": run.request.commit},
    }


def prepare(run: Run) -> Prepared:
    """Check RUN, create its checkout, and write what its client needs."""
    table = cast("Afakt", run.host.afakt)
    limit = checked_limit(run, table)
    preflight.announce_access(run)
    preflight.check_posting(run)
    request, name = run.request, run.files.name
    clone = Path(repo.clone_path(run.home, request.repo))
    token = partial(credentials.fetch_token, request, run.settings)
    with run.measure_setup("worktree"):
        # No environment for the hooks, because no harness commits here.
        process_group.prepare(
            lambda: worktree_checkout.create(
                clone, name, request, token, hook_env=None
            ),
            run.files,
            run.deadline,
            run.settings.kill_grace_seconds,
        )
    paths = planned_paths(run)
    spec = {
        "socket": table.socket,
        # The client's parent is this process. The checkout's process has ended.
        "parent": os.getpid(),
        "seconds": limit - CLIENT_MARGIN,
        "request": launch_request(run, table, limit, paths.worktree),
    }
    spec_file = run.tmpdir / "afakt.spec.json"
    runfiles.atomic(spec_file, json.dumps(spec))
    client = ("-I", "-m", "tbhbdev.agent.afakt_client", str(spec_file))
    return Prepared(
        paths,
        credentials.Delivery({}, None, request.claude_profile),
        None,
        client=(sys.executable, *client, str(run.files.path("afakt.json"))),
    )
