# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Preview or perform a pull request merge with a clean commit message."""

import os
import sys
from typing import TYPE_CHECKING

import httpx2

from tbhbdev import github_tls, secrets
from tbhbdev.gh_app.api import API, TIMEOUT, detail, json_object, mint_token
from tbhbdev.gh_app.runtime import GhAppError, default_env
from tbhbdev.install.git.hooks import require_git_hooks
from tbhbdev.merge import write
from tbhbdev.merge.compose import build_message, require_final_body
from tbhbdev.merge.evidence import commit_messages, view_entries
from tbhbdev.merge.github import (
    ATTRIBUTION,
    REVIEWS_APP,
    check_repository,
    fetch_reviews,
    queue_state,
    verify_head,
)
from tbhbdev.merge.message import require_clean_message
from tbhbdev.merge.options import build_parser, merge_args, preview
from tbhbdev.merge.queue import queue_removal, queue_result
from tbhbdev.merge.renovate import renovate_body
from tbhbdev.merge.review_gate import approving_review, caller_refusal, check_run_ids
from tbhbdev.merge.rules import requires_queue
from tbhbdev.pull_request.attribution import posting_value
from tbhbdev.pull_request.publish import scan_secrets
from tbhbdev.pull_request.repository import repo_visibility
from tbhbdev.pull_request.tools import GH

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tbhbdev.merge.evidence import PullRequest
    from tbhbdev.merge.message import Message

BYPASS_REPO = "tbhb-dev/tbhbdev"
BYPASS_ITEM = "host-0-shared/github-app-tbhb-dev-agent-bypass-merge"
BYPASS_PERMISSIONS = {"contents": "write", "pull_requests": "write"}
REFUSAL = "not merging around the queue: "
MERGED = 200


def bypass_caller(request: PullRequest, target: str) -> dict[str, str]:
    """The caller's attributes, once the repository and the caller are accepted.

    Raises:
        SystemExit: Another repository, an unknown caller or the caller's own PR.
    """
    if target != BYPASS_REPO:
        error = f"{REFUSAL}only {BYPASS_REPO} may bypass"
        raise SystemExit(error)
    caller = dict(ATTRIBUTION.attr_pattern.findall(posting_value(os.environ) or ""))
    messages = commit_messages(view_entries(request.commits, "commits"), request.head)
    if why := caller_refusal([*messages, request.body], caller, ATTRIBUTION):
        raise SystemExit(REFUSAL + why)
    return caller


def put_merge(
    token: str, target: str, number: int, payload: dict[str, str]
) -> tuple[int, str]:
    """Merge the PR at its head with the token; the status and GitHub's message."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Authorization": f"Bearer {token}",
    }
    try:
        with httpx2.Client(
            base_url=API,
            headers=headers,
            timeout=TIMEOUT,
            trust_env=False,
            verify=github_tls.public_roots(),
        ) as client:
            reply = client.put(f"/repos/{target}/pulls/{number}/merge", json=payload)
    except httpx2.HTTPError as exc:
        return 0, type(exc).__name__
    return reply.status_code, detail(json_object(reply))


def bypass_merge(
    request: PullRequest,
    target: str,
    number: int,
    caller: dict[str, str],
    message: Message,
) -> int:
    """Merge around the queue with a one-call App token, auditing each step.

    The token lives in this process only. The intent row is written before the
    first call that needs the token, and a failed write stops the merge.
    """
    reviews = fetch_reviews(target, number, request.head)
    review, review_launch = approving_review(
        REVIEWS_APP, request.head, reviews, ATTRIBUTION
    )
    row: dict[str, object] = {
        "repo": target,
        "pr": number,
        "head": request.head,
        "review": review,
        "review_launch": review_launch,
        "check_runs": check_run_ids(view_entries(request.rollup, "statusCheckRollup")),
        "caller_launch": caller["launch"],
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
    except (secrets.SecretsError, GhAppError, OSError, ValueError) as exc:
        status, reason = 0, f"token mint {type(exc).__name__}"
    row["result"] = "merged" if status == MERGED else f"failed: {status} {reason}"
    try:
        write.bypass_row(row)
    except OSError as exc:
        print(f"warning: the audit result was not written: {exc}", file=sys.stderr)
    if status == MERGED:
        print(f"PR #{number} merged around the queue")
        return 0
    print(f"merge refused: {status} {reason}", file=sys.stderr)
    return 1


def main(argv: Sequence[str] | None = None, prog: str | None = None) -> int:
    """Preview or merge the verified head with an explicit subject and body."""
    parser = build_parser(prog)
    parser.add_argument(
        "--bypass", action="store_true", help="merge around the queue (--expect-head)"
    )
    args = parser.parse_args(argv)
    if args.bypass and not args.expect_head:
        error = f"{REFUSAL}--bypass needs --expect-head"
        raise SystemExit(error)
    if not require_git_hooks(os.environ):
        return 1
    number = args.number
    request, target, rules = verify_head(number, args.expect_head)
    check_repository(target)
    caller = bypass_caller(request, target) if args.bypass else {}
    queued = requires_queue(rules) and not args.bypass
    body = renovate_body(request.body) if request.renovate else request.body
    message = build_message(
        request.title, number, body, agent=request.agent and not request.renovate
    )
    require_clean_message(message, number)
    if not request.renovate:
        require_final_body(request.body)
    # A MERGE queue keeps the explicit subject and body. Remember the last
    # removal so a previous event cannot be mistaken for this merge result.
    previous_removal = queue_removal(queue_state(target, number))[0] if queued else ""
    scan_secrets(
        message.text(), f"the commit message for PR #{number}", repo_visibility(target)
    )
    gh_args = merge_args(number, request.head, message.subject)
    if args.dry_run:
        if args.bypass:
            print(f"would bypass the merge queue for PR #{number} at {request.head}")
        print(preview([GH, *gh_args], message), end="")
        return 0
    if args.bypass:
        return bypass_merge(request, target, number, caller, message)
    done = write.gh_write("merge", (target, number), gh_args, stdin=message.body)
    if queued and done.returncode == 0:
        print(done.stderr, end="", file=sys.stderr)
        print(queue_result(queue_state(target, number), number, previous_removal))
        return 0
    print(done.stdout, end="")
    print(done.stderr, end="", file=sys.stderr)
    return done.returncode
