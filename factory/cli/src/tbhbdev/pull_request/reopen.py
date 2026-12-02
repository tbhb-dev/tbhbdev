# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Reopen a closed pull request."""

from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request.tools import GH


def reopen(number: int) -> int:
    """Reopen closed PR N; gh's exit code."""
    return pr_github.invoke_gh([GH, "pr", "reopen", str(number)], "")[0]
