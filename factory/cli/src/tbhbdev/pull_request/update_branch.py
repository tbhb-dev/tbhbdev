# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Bring a pull request's branch up to date with its base."""

from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request.tools import GH


def update_branch(number: int) -> int:
    """Merge PR N's base into its branch through the API; gh's exit code."""
    return pr_github.invoke_gh([GH, "pr", "update-branch", str(number)], "")[0]
