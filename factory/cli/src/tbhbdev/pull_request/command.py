# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Parse and dispatch the pull request CLI commands."""

import os
import sys
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, cast

from tbhbdev import userconfig
from tbhbdev.config import host_names, loader
from tbhbdev.gh_app.shim import agent_operation
from tbhbdev.identity.records import AttributionError
from tbhbdev.install.git.hooks import require_git_hooks

if TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping, Sequence

    from tbhbdev.pull_request.draft import Checked
from tbhbdev import run_log
from tbhbdev.pull_request import attribution as pr_attribution
from tbhbdev.pull_request import draft_io as pr_draft_io
from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request import publish as pr_publish
from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request import sizing as pr_sizing
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.arguments import build_parser
from tbhbdev.pull_request.attribution import description, live_pr, pr_trailers
from tbhbdev.pull_request.checks import checks
from tbhbdev.pull_request.delete_branch import delete_pr_branch
from tbhbdev.pull_request.delete_orphan_branch import delete_orphan_branch
from tbhbdev.pull_request.hook import hook
from tbhbdev.pull_request.metadata import gh_args, target_of_pr, valid_issue_reference
from tbhbdev.pull_request.prose import LINTERS
from tbhbdev.pull_request.ready import ready
from tbhbdev.pull_request.rebase import rebase
from tbhbdev.pull_request.reopen import reopen
from tbhbdev.pull_request.repository import repo_visibility
from tbhbdev.pull_request.rerun import rerun, rerun_stuck
from tbhbdev.pull_request.retitle import retitle
from tbhbdev.pull_request.tools import (
    COG,
    GH,
    GIT,
    GITLEAKS,
    SCC,
)
from tbhbdev.pull_request.update_branch import update_branch
from tbhbdev.support import preflight_gate


def command(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    """Resolve the tools for check and create before running the subcommand."""
    if args.command == "create" and not require_git_hooks(env):
        return 1
    if args.command not in ("check", "create"):
        return _run_command(args, env)
    names = (COG, *(name for name, _, _ in LINTERS), GIT, SCC)
    unwrapped = (GITLEAKS,)
    if args.command == "create":
        names += (GITLEAKS, GH)
    with pr_tools.resolved_tools(names, unwrapped=unwrapped):
        return _run_command(args, env)


def _refuse_create(message: str, verb: str = "create") -> bool:
    """Print the refusal, append it to the run log, and answer False."""
    print(f"tbhbdev pr: {message}", file=sys.stderr)
    run_log.record_refusal(f"pr {verb}", message)
    return False


def _can_create(env: Mapping[str, str]) -> bool:
    code, branch = pr_tools.git("branch", "--show-current")
    if code or not branch:
        return _refuse_create("cannot read the current branch")
    if host_names.contains_host_name(branch, loader.known_host_names()):
        return _refuse_create("branch name contains a host name")
    if agent_operation(env):
        _, sha = pr_tools.git("rev-parse", "HEAD")
        reason = preflight_gate.check(sha or "HEAD")
        if reason:
            run_log.record_refusal("pr create", reason)
        return not reason
    return True


def _create_from_draft(
    args: argparse.Namespace,
    checked: Checked,
    env: Mapping[str, str],
    issue: str | None,
) -> int:
    """Render, scan, and publish a checked draft."""
    base = pr_repository.base_of(checked.meta)
    root, line = pr_attribution.opened_by(env)
    body = description(checked, env, pr_attribution.branch_trailers(base), line)
    if issue is not None:
        body = pr_attribution.with_issue(body, checked, issue)
    try:
        pr_publish.post_text(checked.title, body, pr_repository.base_visibility())
    except SystemExit as exc:
        run_log.record_refusal("pr create", str(exc))
        raise
    argv = [GH, "pr", "create", "--title", checked.title, "--body-file", "-"]
    argv += gh_args(checked.meta, base)
    return pr_publish.create_pr(argv, body, root, dry_run=args.dry_run)


def _edit(args: argparse.Namespace, checked: Checked, env: Mapping[str, str]) -> int:
    """Rebuild the body of the pull request from the checked draft."""
    if args.issue is not None and not valid_issue_reference(args.issue):
        _refuse_create("--issue must be OWNER/REPO#N", "edit")
        return 1
    line, note, url, live_issue = live_pr(args.pr)
    target = target_of_pr(url)
    if note and note not in checked.rendered:
        checked = replace(checked, rendered=[*checked.rendered, "", note])
    issue = args.issue if args.issue is not None else live_issue
    if issue is not None:
        checked = pr_attribution.with_issue_paragraph(checked, issue)
    body = description(checked, env, pr_trailers(args.pr, target), line)
    pr_publish.post_text(checked.title, body, repo_visibility(target))
    argv = [
        GH,
        "pr",
        "edit",
        str(args.pr),
        "--title",
        checked.title,
        "--body-file",
        "-",
    ]
    labels = cast("list[str]", checked.meta.get("labels", []))  # pragma: no mutate
    for label in labels:
        argv += ["--add-label", label]
    return pr_github.invoke_gh(argv, body)[0]


def _run_command(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    """Check the draft and carry out the requested action."""
    issue = None
    if args.command == "create":
        issue = getattr(args, "issue", None)
        if issue is None:
            issue = env.get("TBHBDEV_ISSUE")
        if issue is not None and not valid_issue_reference(issue):
            _refuse_create("--issue or TBHBDEV_ISSUE must be OWNER/REPO#N")
            return 1
        if not _can_create(env):
            return 1
    checked = pr_draft_io.read_checked(args.draft)
    if args.command in ("check", "create"):
        pr_sizing.check_size(args, checked)
    if checked.problems:
        if args.command == "create":
            line, why = checked.problems[0]
            run_log.record_refusal("pr create", f"{args.draft}:{line}: {why}")
        return 1
    if args.command == "check":
        print("OK: the draft conforms")
        return 0
    if args.command == "create":
        return _create_from_draft(args, checked, env, issue)
    return _edit(args, checked, env)


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    prog: str | None = None,
) -> int:
    """Parse the command line and run it."""
    args = build_parser(prog).parse_args(argv)
    env = os.environ if env is None else env
    if args.command == "hook":
        return hook(args.harness)
    if args.command == "rerun":
        return (rerun_stuck if args.stuck else rerun)(args.pr)
    if args.command == "delete-orphan-branch":
        return delete_orphan_branch(args.branch, args.expect)
    by_pr = {
        "delete-branch": delete_pr_branch,
        "checks": checks,
        "ready": ready,
        "rebase": rebase,
        "reopen": reopen,
        "update-branch": update_branch,
    }
    if args.command == "retitle":
        by_pr["retitle"] = partial(retitle, title=args.title)
    if args.command in by_pr:
        return by_pr[args.command](args.pr)
    try:
        return command(args, env)
    except userconfig.ConfigError as exc:
        print(f"tbhbdev pr: {exc}", file=sys.stderr)
    except AttributionError:
        print(
            "tbhbdev pr: Attribution couldn't be resolved. Retry the pull "
            "request command from the main session after the subagent's command "
            "finishes and its session record is available.",
            file=sys.stderr,
        )
    return 1
