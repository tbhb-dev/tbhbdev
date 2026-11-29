# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Let an operator or coordinator delete an origin branch with no live PR.

The server deletes the branch only while its tip matches the expected SHA.
In a managed run the pre-push guard refuses deletion outside agent/ branches.
"""

import re
import sys
from urllib.parse import quote

from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.branch_rules import require_unprotected
from tbhbdev.pull_request.tools import GH


def require_deletable_name(branch: str) -> None:
    """Refuse main and any name that is not a valid branch name.

    Raises:
        SystemExit: The name is main or is not a valid ref.
    """
    code, _ = pr_tools.git("check-ref-format", f"refs/heads/{branch}")
    if branch == "main" or code:
        message = f"refusing to delete branch {branch}"
        raise SystemExit(message)


def require_at(branch: str, data: object, expected: str) -> None:
    """Refuse to delete a branch whose tip is not the expected commit."""
    commit = data.get("commit") if isinstance(data, dict) else None
    sha = commit.get("sha") if isinstance(commit, dict) else None
    if sha != expected:
        message = f"branch {branch} is not at the expected commit"
        raise SystemExit(message)


def require_no_live_pr(repo: str, branch: str) -> None:
    """Refuse when the branch is the head of an open or merged pull request.

    Raises:
        SystemExit: A live pull request exists or the list can't be read.
    """
    for pr in pr_github.gh_json(
        [
            *["pr", "list", "--repo", f"github.com/{repo}", "--head", branch],
            *["--state", "all", "--json", "number,state"],
        ]
    ):
        if pr.get("state") in ("OPEN", "MERGED"):
            message = f"branch {branch} has {pr['state']} PR {pr['number']}"
            raise SystemExit(message)


def _branch_data(repo: str, ref: str) -> object:
    done = pr_tools.run(
        [
            pr_tools.find_tool(GH),
            *["api", "--hostname", "github.com", f"repos/{repo}/branches/{ref}"],
        ]
    )
    return pr_github.gh_data(done)


def delete_orphan_branch(branch: str, expected: str) -> int:
    """Delete an unprotected origin branch that has no open or merged PR.

    Raises:
        SystemExit: The expected SHA is invalid, the branch is unsafe to
            delete or can't be read, or the branch moved.
    """
    expected = expected.lower()
    if not re.fullmatch(r"[0-9a-f]{40}", expected):
        message = "--expect must be a 40-digit hexadecimal SHA"
        raise SystemExit(message)

    require_deletable_name(branch)
    repo = pr_repository.origin_repository(allow_push_fallback=True)
    ref = quote(branch, safe="")
    data = _branch_data(repo, ref)
    require_unprotected(branch, data)
    require_at(branch, data, expected)
    require_no_live_pr(repo, branch)

    branch_ref = f"refs/heads/{branch}"
    done = pr_tools.run(
        [
            pr_tools.git_executable(),
            "push",
            f"--force-with-lease={branch_ref}:{expected}",
            "origin",
            f":{branch_ref}",
        ]
    )
    output = f"{done.stderr}\n{done.stdout}".lower()
    if done.returncode and (
        "(stale info)" in output
        or re.search(r"(?<![\w/.-])(?:force-with-)?lease\b", output)
        or f"but expected {expected}" in output
    ):
        message = f"branch {branch} moved. Nothing was deleted."
        raise SystemExit(message)
    print(done.stdout, end="")
    print(done.stderr, end="", file=sys.stderr)
    return done.returncode
