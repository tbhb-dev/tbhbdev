# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Delete an origin branch that has no open or merged pull request."""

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
    if not expected or sha != expected:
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

    Reading the tip again just before the REST delete narrows the race
    window. A push between the final read and the delete can still be lost.

    Raises:
        SystemExit: The branch is unsafe to delete or can't be read.
    """
    require_deletable_name(branch)
    repo = pr_repository.origin_repository(allow_push_fallback=True)
    ref = quote(branch, safe="")
    data = _branch_data(repo, ref)
    require_unprotected(branch, data)
    require_at(branch, data, expected)
    require_no_live_pr(repo, branch)
    require_at(branch, _branch_data(repo, ref), expected)
    return pr_github.invoke_gh(
        [
            *[GH, "api", "--hostname", "github.com", "--method", "DELETE"],
            f"repos/{repo}/git/refs/heads/{ref}",
        ],
        "",
    )[0]
