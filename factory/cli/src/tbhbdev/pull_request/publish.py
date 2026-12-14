# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Scan pull request text, create the pull request, and record its opener."""

import sys
from typing import TYPE_CHECKING

from tbhbdev import run_log
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request import opened
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.publication import (
    created_ref,
    creation_errors,
    existing_pr_problem,
)
from tbhbdev.pull_request.tools import GH, GITLEAKS

if TYPE_CHECKING:
    from collections.abc import Callable


def scan_secrets(
    text: str, what: str, visibility: str, *, gitleaks: str | None = None
) -> None:
    """Refuse text that gitleaks flags; see ``tbhbdev.guard.secret_scan``.

    ``visibility`` is that of the repository the text is posted to, which the
    caller reads once per command, with ``repo_visibility`` or
    ``base_visibility``. ``gitleaks`` is a scanner the caller already found;
    without it, the scanner is found from the worktree and PATH.
    """
    secret_scan.scan(
        text,
        what,
        root=pr_tools.root(),
        gitleaks=gitleaks or pr_tools.find_tool(GITLEAKS, unwrapped=True),
        visibility=visibility,
    )


def scan_problems(text: str, first: int, what: str) -> list[tuple[int, str]]:
    """Scan text under the full private config and map findings to draft lines."""
    try:
        scan_secrets(text, what, visibility="")
    except secret_scan.FindingRefusal as exc:
        return [
            (first + line - 1, f"gitleaks: rule {rule}") for line, rule in exc.findings
        ]
    except SystemExit as exc:
        return [(first, str(exc))]
    except OSError, UnicodeError:
        return [(first, f"cannot scan {what} for secrets")]
    return []


def post_text(
    title: str, body: str, visibility: str, *, scan: Callable[..., None] | None = None
) -> None:
    """Scan the PR title and body as gh would post them."""
    (scan or scan_secrets)(
        f"{title}\n\n{body}", "the PR title and body", visibility=visibility
    )


def create_pr(argv: list[str], body: str, root: str | None, *, dry_run: bool) -> int:
    """Refuse an existing open PR, including a race reported by gh create."""
    done = pr_tools.run(
        [pr_tools.find_tool(GH), "pr", "view", "--json", "number,state,url"]
    )
    data = pr_github.gh_data(done)
    problem = existing_pr_problem(data, done.returncode, done.stdout, done.stderr)
    if problem is not None:
        print(problem, file=sys.stderr)
        run_log.record_refusal("pr create", problem)
        return 1
    if dry_run:
        return pr_github.invoke_gh(argv, body, dry_run=True)[0]
    argv[0] = pr_tools.find_tool(GH)
    done = pr_tools.run(argv, stdin=body)
    errors = creation_errors(done.returncode, done.stdout, done.stderr)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        run_log.record_refusal("pr create", errors[0])
        return 1
    print(done.stdout, end="")
    print(done.stderr, end="", file=sys.stderr)
    if root is None:
        return 0
    return record_created(root, done.stdout)


def record_created(root: str, stdout: str) -> int:
    """Add the PR that gh printed to the opener's ledger; the exit code.

    Once the PR exists, a ledger that can't be written only warns.
    """
    ref = created_ref(stdout)
    if ref is None:
        print("gh printed no pull request URL; nothing was recorded", file=sys.stderr)
        return 1
    try:
        opened.record_opened(root, [ref])
    except (opened.LedgerError, OSError) as exc:
        message = f"warning: the PR is open, but the ledger was not updated: {exc}"
        print(message, file=sys.stderr)
    return 0
