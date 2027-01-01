# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Read and write GitHub pull request data through gh."""

import json
import shlex
import sys
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    import subprocess  # nosec B404
    from collections.abc import Sequence
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.tools import GH
lazy from tbhbdev.support.json import JSON

# GitHub answers 403 on `/user` for an App's installation token, but `viewer`
# works for it and for a user token. An App's login reads `NAME[bot]` here.
ACCOUNT_LOGIN_ARGS = (
    *("api", "graphql", "--hostname", "github.com"),
    *("-f", "query={ viewer { login } }"),
    *("--jq", ".data.viewer.login"),
)


def gh_data(
    done: subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes],
) -> object:
    """The JSON that gh printed, or None when gh failed or printed none."""
    if done.returncode != 0:
        return None
    try:
        return json.loads(done.stdout)
    except ValueError:
        return None


def invoke_gh(
    argv: list[str], body: str, *, dry_run: bool = False, quiet: bool = False
) -> tuple[int, str]:
    """Run gh, or show what would run. Pass output and errors through unless quiet.

    Returns gh's exit code and its standard output.
    """
    if dry_run:
        print(shlex.join(argv))
        print()
        print(body, end="")
        return 0, ""
    argv[0] = pr_tools.find_tool(GH)
    done = pr_tools.run(argv, stdin=body)
    if not quiet:
        print(done.stdout, end="")
        print(done.stderr, end="", file=sys.stderr)
    return done.returncode, done.stdout


AUTO_MERGE = (
    "mutation($id: ID!) { enablePullRequestAutoMerge("
    "input: {pullRequestId: $id, mergeMethod: MERGE}) { clientMutationId } }"
)


def request_auto_merge(number: str, repo: str) -> str:
    """Let GitHub merge PR N of github.com's ``repo`` once its ruleset is met.

    The mutation only turns auto-merge on. ``gh pr merge --auto`` would merge at
    once where no rule holds the pull request back.

    Returns an empty string once it's on, or else why it isn't.
    """
    gh = pr_tools.find_tool(GH)
    view = ["pr", "view", number, "--repo", f"github.com/{repo}", "--json", "id"]
    done = pr_tools.run([gh, *view, "--jq", ".id"])
    if done.returncode == 0:
        fields = ["-f", f"query={AUTO_MERGE}", "-f", f"id={done.stdout.strip()}"]
        host = ["--hostname", "github.com"]
        done = pr_tools.run([gh, "api", "graphql", *host, *fields])
    if done.returncode == 0:
        return ""
    why = " ".join((done.stderr or done.stdout).split())
    return why or f"gh exited {done.returncode}"


def warn_auto_merge_off(number: str, why: str) -> None:
    """Say that PR N has no auto-merge."""
    print(f"warning: auto-merge is off for PR {number}: {why}", file=sys.stderr)


def gh_json(argv: Sequence[str]) -> list[JSON]:
    """A gh command's JSON list output.

    Raises:
        SystemExit: gh fails or prints something other than a JSON list.
    """
    done = pr_tools.run([pr_tools.find_tool(GH), *argv])
    data = gh_data(done)
    if not isinstance(data, list):
        why = " ".join((done.stderr or done.stdout).split())
        message = f"gh {' '.join(argv[:2])} failed: {why}"
        raise SystemExit(message)
    return cast("list[JSON]", data)  # pragma: no mutate


def head_of(number: int) -> str:
    """PR N's head commit.

    Raises:
        SystemExit: gh can't read the pull request.
    """
    done = pr_tools.run(
        [pr_tools.find_tool(GH), "pr", "view", str(number), "--json", "headRefOid"]
    )
    data = gh_data(done)
    if not isinstance(data, dict):
        why = " ".join((done.stderr or done.stdout).split())
        message = f"cannot read the head of PR {number}: {why}"
        raise SystemExit(message)
    return str(cast("JSON", data)["headRefOid"])  # pragma: no mutate
