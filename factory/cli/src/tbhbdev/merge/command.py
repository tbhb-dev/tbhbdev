# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Preview or perform a pull request merge with a clean commit message."""

import os
import shlex
import sys
from typing import TYPE_CHECKING

import httpx2

from tbhbdev import secrets
from tbhbdev.gh_app.api import detail, github_client, json_object, mint_token
from tbhbdev.gh_app.runtime import GitHubAppError, default_env
from tbhbdev.install.git.hooks import require_git_hooks
from tbhbdev.merge import write
from tbhbdev.merge.compose import build_message
from tbhbdev.merge.evidence import commit_messages, pending_checks, rollup_entries
from tbhbdev.merge.github import (
    ATTRIBUTION,
    REVIEWS_APP,
    check_repository,
    fetch_reviews,
    pull_commits,
    queue_state,
    verify_head,
)
from tbhbdev.merge.options import (
    build_parser,
    disarm_args,
    edit_args,
    merge_args,
    preview,
)
from tbhbdev.merge.queue import queue_removal, queue_result
from tbhbdev.merge.renovate import renovate_body
from tbhbdev.merge.review_gate import approving_review, caller_refusal, check_run_ids
from tbhbdev.merge.rules import requires_queue
from tbhbdev.pull_request.attribution import posting_value, session_refusal
from tbhbdev.pull_request.publish import scan_secrets
from tbhbdev.pull_request.repository import repo_visibility
from tbhbdev.support.timestamps import utc_offset_now
from tbhbdev.support.tools import GH
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    import argparse
    from collections.abc import Sequence

    from tbhbdev.merge.evidence import PullRequest
    from tbhbdev.merge.message import Message

BYPASS_REPOS = ("tbhb-dev/afakt", "tbhb-dev/tbhbdev")
# The coordinator, the one caller that may bypass, is a Claude Code session.
BYPASS_HARNESS = "claude-code"
BYPASS_ITEM = "host-0-shared/github-app-tbhb-dev-agent-bypass-merge"
BYPASS_PERMISSIONS = {"contents": "write", "pull_requests": "write"}
REFUSAL = "not merging around the queue: "
MERGED = 200


def bypass_session() -> dict[str, str]:
    """The caller's attributes, once it is accepted as the coordinator.

    Raises:
        SystemExit: A managed run, an unknown caller or another harness.
    """
    if why := session_refusal(os.environ, "bypass the merge queue"):
        raise SystemExit(REFUSAL + why)
    caller = dict(ATTRIBUTION.attr_pattern.findall(posting_value(os.environ) or ""))
    if caller.get("harness", "").partition(":")[0] != BYPASS_HARNESS:
        error = f"{REFUSAL}only a Claude Code session may bypass the merge queue"
        raise SystemExit(error)
    return caller


def check_bypass_target(
    request: PullRequest, target: str, number: int, caller: dict[str, str]
) -> None:
    """Accept the repository, and a PR that the caller didn't write.

    Raises:
        SystemExit: Another repository or the caller's own PR.
    """
    if target not in BYPASS_REPOS:
        error = f"{REFUSAL}only {' and '.join(BYPASS_REPOS)} may bypass"
        raise SystemExit(error)
    messages = commit_messages(pull_commits(request, target, number), request.head)
    if why := caller_refusal([*messages, request.body], caller, ATTRIBUTION):
        raise SystemExit(REFUSAL + why)


def put_merge(
    token: str, target: str, number: int, payload: dict[str, str]
) -> tuple[int, str]:
    """Merge the PR at its head with the token; the status and GitHub's message."""
    try:
        with github_client(token) as client:
            reply = client.put(f"/repos/{target}/pulls/{number}/merge", json=payload)
    except httpx2.HTTPError as exc:
        return 0, type(exc).__name__
    return reply.status_code, detail(json_object(reply))


def bypass_merge(
    request: PullRequest,
    target: str,
    args: argparse.Namespace,
    caller: dict[str, str],
    message: Message,
) -> int:
    """Merge around the queue with a one-call App token, auditing each step.

    The token lives in this process only. The intent row is written before the
    first call that needs the token, and a failed write stops the merge.
    """
    number = args.number
    stated = " ".join(args.reason.split())
    waiting = pending_checks(request.rollup)
    reviews, total = fetch_reviews(target, number, request.head)
    review, review_launch = approving_review(
        REVIEWS_APP, request.head, reviews, ATTRIBUTION
    )
    row: JSON = {
        "repo": target,
        "pr": number,
        "head": request.head,
        "review": review,
        "review_launch": review_launch,
        "check_runs": check_run_ids(rollup_entries(request.rollup, total)),
        "caller_session": caller["session"],
        "reason": stated,
        "allow_pending": args.allow_pending,
        "pending_checks": waiting,
        "result": "intent",
    }
    try:
        write.bypass_row(row)
    except OSError as exc:
        error = f"not merging: the audit row was not written: {exc}"
        raise SystemExit(error) from exc
    try:
        token = mint_token(
            default_env(),
            app_id=secrets.read(f"{BYPASS_ITEM}/app_id"),
            pem=secrets.read(f"{BYPASS_ITEM}/private_key"),
            repository=target,
            permissions=BYPASS_PERMISSIONS,
        ).token
        payload = {
            "merge_method": "merge",
            "sha": request.head,
            "commit_title": message.subject,
            "commit_message": message.body,
        }
        status, reason = put_merge(token, target, number, payload)
    except (secrets.SecretsError, GitHubAppError, OSError, ValueError) as exc:
        status, reason = 0, f"token mint {type(exc).__name__}"
    row["result"] = "merged" if status == MERGED else f"failed: {status} {reason}"
    try:
        write.bypass_row(row)
    except OSError as exc:
        print(f"warning: the audit result was not written: {exc}", file=sys.stderr)
    if status == MERGED:
        print(f"PR #{number} merged around the queue")
        print(
            f"{utc_offset_now()} bypass-merge {target} pr={number} "
            f"head={request.head} {pending_note(waiting)}; reason: {stated}"
        )
        return 0
    print(f"merge refused: {status} {reason}", file=sys.stderr)
    return 1


def pending_note(waiting: Sequence[str]) -> str:
    """Which checks a bypass didn't wait for, for the log line."""
    return "pending=" + (",".join(waiting) or "none")


def set_body(target: str, number: int, body: str) -> int:
    """Set the PR body, which the merge queue reads; the edit restarts CI."""
    edited = write.gh_write(
        "merge-body", (target, number), edit_args(number), stdin=body
    )
    if edited.returncode:
        print(edited.stdout, end="")
        print(edited.stderr, end="", file=sys.stderr)
    return edited.returncode


def disarm(target: str, number: int) -> int:
    """Turn auto-merge off so the merge queue sees the PR again."""
    off = write.gh_write("merge-rearm", (target, number), disarm_args(number))
    if off.returncode:
        print(off.stdout, end="")
        print(off.stderr, end="", file=sys.stderr)
    return off.returncode


def add_bypass_arguments(parser: argparse.ArgumentParser) -> None:
    """The flags of a merge around the queue."""
    parser.add_argument(
        "--bypass",
        action="store_true",
        help="merge around the queue (--expect-head, --reason)",
    )
    parser.add_argument("--reason", metavar="TEXT", help="why, for the bypass log")
    parser.add_argument(
        "--allow-pending",
        action="store_true",
        help="bypass although checks are still pending",
    )


def check_flags(args: argparse.Namespace) -> None:
    """Refuse a flag combination that cannot work."""
    if not args.bypass:
        if args.reason is not None or args.allow_pending:
            error = "not merging: --reason and --allow-pending need --bypass"
            raise SystemExit(error)
        return
    if not args.expect_head:
        error = f"{REFUSAL}--bypass needs --expect-head"
        raise SystemExit(error)
    if args.rearm:
        error = f"{REFUSAL}--rearm cannot go with --bypass"
        raise SystemExit(error)
    if not (args.reason or "").strip():
        error = f"{REFUSAL}--bypass needs a --reason"
        raise SystemExit(error)


def dry_run_text(
    number: int, gh_args: Sequence[str], message: Message, new_body: str | None
) -> str:
    """The commands and message a merge would use, with the body edit if due."""
    edit = "" if new_body is None else shlex.join([GH, *edit_args(number)]) + "\n"
    return edit + preview([GH, *gh_args], message)


def write_merge(
    target: str,
    number: int,
    gh_args: Sequence[str],
    message: Message,
    previous_removal: str | None,
) -> int:
    """Merge with gh; a queued merge (a removal is given) reports the queue."""
    done = write.gh_write("merge", (target, number), gh_args, stdin=message.body)
    if previous_removal is not None and done.returncode == 0:
        print(done.stderr, end="", file=sys.stderr)
        print(queue_result(queue_state(target, number), number, previous_removal))
        return 0
    print(done.stdout, end="")
    print(done.stderr, end="", file=sys.stderr)
    return done.returncode


def compose_message(request: PullRequest, number: int) -> tuple[str, Message]:
    """The body to merge with and its checked message; a Renovate PR gets a list."""
    body = renovate_body(request.body) if request.renovate else request.body
    kind = "renovate" if request.renovate else "agent" if request.agent else "human"
    return body, build_message(request.title, number, body, kind=kind)


def main(argv: Sequence[str] | None = None, prog: str | None = None) -> int:
    """Preview or merge the verified head with an explicit subject and body."""
    parser = build_parser(prog)
    add_bypass_arguments(parser)
    args = parser.parse_args(argv)
    check_flags(args)
    if not require_git_hooks(os.environ):
        return 1
    number = args.number
    caller = bypass_session() if args.bypass else {}
    request, target, rules = verify_head(
        number,
        args.expect_head,
        bypass=args.bypass,
        allow_pending=args.allow_pending,
    )
    check_repository(target)
    if args.bypass:
        check_bypass_target(request, target, number, caller)
    queued = requires_queue(rules) and not args.bypass
    body, message = compose_message(request, number)
    # The queue ignores the subject and body passed to gh pr merge: it builds the
    # merge commit from the PR body, so a body that already matches is left
    # alone: an edit restarts CI. The body is posted as written, with its
    # headings, so the pr-loop heading check still passes. Remember the last
    # removal so a previous event cannot be mistaken for this merge result.
    new_body = body if queued and body != request.body else None
    previous_removal = queue_removal(queue_state(target, number))[0] if queued else ""
    scan_secrets(
        message.text(), f"the commit message for PR #{number}", repo_visibility(target)
    )
    gh_args = merge_args(number, request.head, message.subject)
    if args.dry_run:
        if args.bypass:
            print(
                f"would bypass the merge queue for PR #{number} at {request.head} "
                f"{pending_note(pending_checks(request.rollup))}"
            )
        print(dry_run_text(number, gh_args, message, new_body), end="")
        return 0
    if args.bypass:
        return bypass_merge(request, target, args, caller, message)
    removal = previous_removal if queued else None
    if new_body is not None and (failed := set_body(target, number, new_body)):
        return failed
    if args.rearm and (failed := disarm(target, number)):
        return failed
    return write_merge(target, number, gh_args, message, removal)
