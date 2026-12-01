# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Change the title of a pull request and nothing else."""

import sys

from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request import prose as pr_prose
from tbhbdev.pull_request import publish as pr_publish
from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request.tools import GH


def retitle(number: int, title: str) -> int:
    """Set pull request N's title, after the checks ``pr create`` makes of one.

    The title must be a Conventional Commit header that fits the limit, and
    must pass the secret scan. ``gh pr edit`` receives no body or label option,
    so it leaves both as they were.
    """
    problems = pr_prose.title_problems(title)
    for why in problems:
        print(f"tbhbdev alpha pr retitle: {why}", file=sys.stderr)
    if problems:
        return 1
    repo = pr_repository.origin_repository(allow_push_fallback=True)
    pr_publish.post_text(title, "", pr_repository.repo_visibility(repo))
    words = [GH, "pr", "edit", str(number), "--repo", f"github.com/{repo}"]
    return pr_github.invoke_gh([*words, "--title", title], "")[0]
